-- Softboiled transparency, autorun inside mGBA 0.11. run.py prepends a CFG table
-- (scenario, symbols, stub bytes, roll sites, log and screenshot folder).
--
-- Only setup (new game, party, wild battle) calls game functions. The battle then
-- runs on button presses through its normal move and animation handlers. Critical
-- hits, damage spread and accuracy are fixed by writing gRngValue.
--
-- Records, one per line. "sb" is the Softboiled animation number (0 outside one).
--   anim|frame|move|BLDCNT|BLDALPHA      each move animation as it starts
--   launch|frame|id|isMove               each battle animation of any kind
--   f|sb|rel|BLDCNT|BLDALPHA|shown|eggs  each frame of a Softboiled animation. shown
--                                        counts egg entries in hardware OAM, which
--                                        lags the sprite list by a frame; eggs is
--                                        step:visible:objMode, comma separated
--   sbend|sb|frames|BLDCNT|BLDALPHA      when that animation has finished
--   msg|text, rand|return address        battle messages and game-logic Random() calls
--   turn|n|hp0|hp1|BLDCNT|BLDALPHA       each time the game asks for an action
--   end|outcome                          back on the field

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, RIGHT, LEFT, UP, DOWN, START = 1, 2, 16, 32, 64, 128, 8
local S = CFG.sym

local STARMIE, CHANSEY = 121, 113 -- Starmie is faster and has no contact Ability
local TACKLE, RAGE, SOFT_BOILED, SPLASH, WHIRLPOOL, BRICK_BREAK = 33, 99, 135, 150, 250, 280
local FLAG_SYS_POKEMON_GET = 0x828
local MON_HP, MON_MAX_HP = 86, 88
local BATTLE_MON_SIZE, BM_MOVES, BM_PP, BM_HP = 0x58, 0x0C, 0x24, 0x28
local SPRITE_SIZE, SPRITE_CALLBACK, SPRITE_FLAGS = 0x44, 0x1C, 0x3E
local BLDCNT, BLDALPHA = 0x04000050, 0x04000052

local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

-- Player move slots.
local SB, SPL, BRK, TKL = 0, 1, 2, 3
local MOVES = {SOFT_BOILED, SPLASH, BRICK_BREAK, TACKLE}

-- turns: {player slot, foe move}. After the last one the foe is left on 1 HP and
-- the player's Tackle ends the battle, so a later action and the field are seen.
local function case(turns, extra)
    local c = extra or {}
    c.turns = turns
    c.player = c.player or {CHANSEY, 50}
    c.foe = c.foe or {STARMIE, 30}
    return c
end

local SCENARIOS = {
    ["plain"] = case({{SB, SPLASH}}),
    ["brick-break"] = case({{SB, BRICK_BREAK}}),
    ["rage"] = case({{SB, RAGE}}),
    ["whirlpool"] = case({{SB, WHIRLPOOL}}),
    -- The trigger one turn earlier; nothing else animates in between.
    ["previous-turn"] = case({{SPL, BRICK_BREAK}, {SB, SPLASH}}),
    -- Only the end-of-turn trap animation is left between Whirlpool and Softboiled.
    ["whirlpool-trap"] = case({{SPL, WHIRLPOOL}, {SB, SPLASH}}),
    ["own-brick-break"] = case({{BRK, SPLASH}, {SB, SPLASH}}),
    ["foe-softboiled"] = case({{BRK, SOFT_BOILED}}, {player = {STARMIE, 30}, foe = {CHANSEY, 50}}),
    ["trigger-only"] = case({{SPL, BRICK_BREAK}}),
    ["animations-off"] = case({{SB, BRICK_BREAK}}, {sceneOff = true}),
}

local scenario = assert(SCENARIOS[CFG.scenario], "unknown scenario")

local out = assert(io.open(CFG.log, "w"))
local function log(...)
    local fields = {...}
    for i, v in ipairs(fields) do fields[i] = tostring(v) end
    out:write(table.concat(fields, "|"), "\n")
    out:flush()
end

local frame = 0
local function wait(n)
    for _ = 1, n do coroutine.yield() end
end

local function press(key, after)
    emu:setKeys(key)
    wait(3)
    emu:setKeys(0)
    wait(after or 20)
end

local function shot(name) emu:screenshot(CFG.dir .. "/" .. name .. ".png") end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

local PUNCTUATION = {[0x00] = " ", [0xAB] = "!", [0xAC] = "?", [0xAD] = ".", [0xAE] = "-",
                     [0xB4] = "'", [0xB8] = ",", [0x1B] = "e", [0xFE] = " ", [0xFA] = " ", [0xFB] = " "}

local function message()
    local text = {}
    for i = 0, 119 do
        local c = emu:read8(S.gDisplayedStringBattle + i)
        if c == 0xFF then break end
        if c >= 0xBB and c <= 0xD4 then text[#text + 1] = string.char(65 + c - 0xBB)
        elseif c >= 0xD5 and c <= 0xEE then text[#text + 1] = string.char(97 + c - 0xD5)
        elseif c >= 0xA1 and c <= 0xAA then text[#text + 1] = string.char(48 + c - 0xA1)
        else text[#text + 1] = PUNCTUATION[c] or "" end
    end
    return table.concat(text)
end

---------------------------------------------------------------------------
-- Observation
---------------------------------------------------------------------------
local STEPS = {"AnimSoftBoiledEgg", "AnimSoftBoiledEgg_Step1", "AnimSoftBoiledEgg_Step2",
               "AnimSoftBoiledEgg_Step3", "AnimSoftBoiledEgg_Step3_Callback1",
               "AnimSoftBoiledEgg_Step3_Callback2", "AnimSoftBoiledEgg_Step4",
               "AnimSoftBoiledEgg_Step4_Callback"}
local STEP_OF = {}
for i, name in ipairs(STEPS) do STEP_OF[S[name] + 1] = i - 1 end

local function eggs()
    local found = {}
    for i = 0, 63 do
        local at = S.gSprites + SPRITE_SIZE * i
        local flags = emu:read8(at + SPRITE_FLAGS)
        local step = STEP_OF[emu:read32(at + SPRITE_CALLBACK)]
        if step and flags & 1 == 1 then
            local visible = flags & 4 == 0 and 1 or 0
            found[#found + 1] = step .. ":" .. visible .. ":" .. ((emu:read16(at) >> 10) & 3)
        end
    end
    return table.concat(found, ",")
end

-- Egg entries on screen: double-size affine, semi-transparent, 32x32.
local function shownEggs()
    local count = 0
    for i = 0, 127 do
        local attr0, attr1 = emu:read16(0x07000000 + 8 * i), emu:read16(0x07000002 + 8 * i)
        if attr0 & 0xCF00 == 0x0700 and attr1 & 0xC000 == 0x8000 then count = count + 1 end
    end
    return count
end

local battleStarted, lastMessage = false, ""
local softboileds, sbStart = 0, nil

local function observe()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", text)
    end
    if sbStart then
        local rel = frame - sbStart
        log("f", softboileds, rel, emu:read16(BLDCNT), emu:read16(BLDALPHA), shownEggs(), eggs())
        shot(string.format("sb%d-%04d", softboileds, rel))
        if rel > 2 and emu:read8(S.gAnimScriptActive) == 0 then
            log("sbend", softboileds, rel, emu:read16(BLDCNT), emu:read16(BLDALPHA))
            sbStart = nil
        elseif rel > 900 then
            error("Softboiled animation did not finish")
        end
    end
end

local function within(address, range) return address >= range[1] and address < range[2] end

local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local function setBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local caller = emu:readRegister("lr") & ~1
        for _, range in ipairs(CFG.vblank) do
            if within(caller, range) then return end
        end
        if within(caller, CFG.sites.Cmd_critcalc) then force(1)
        elseif within(caller, CFG.sites.Cmd_adjustnormaldamage) then force(0)
        elseif within(caller, CFG.sites.Cmd_accuracycheck) then force(0) end
        log("rand", string.format("%08x", caller))
    end, S.Random)

    emu:setBreakpoint(function()
        local move = emu:readRegister("r0") & 0xFFFF
        log("anim", frame, move, emu:read16(BLDCNT), emu:read16(BLDALPHA))
        if move == SOFT_BOILED then
            softboileds, sbStart = softboileds + 1, frame
        end
    end, S.DoMoveAnim)

    emu:setBreakpoint(function()
        log("launch", frame, emu:readRegister("r1") & 0xFFFF, emu:readRegister("r2") & 0xFF)
    end, S.LaunchBattleAnimation)
end

---------------------------------------------------------------------------
-- Setup
---------------------------------------------------------------------------
local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    shot("timeout")
    error(string.format("timed out waiting for %s (callback2=%08x, message=%s)", what, cb2(), lastMessage))
end

local function call(name, ...)
    local args = {...}
    emu:write32(MAILBOX, S[name] + 1)
    for i = 1, 8 do emu:write32(MAILBOX + 4 * i, args[i] or 0) end
    emu:write32(MAILBOX + 36, emu:read32(S.gMain)) -- callback1 to restore
    emu:write32(MAILBOX + 44, 0)
    emu:write32(S.gMain, STUB + 1)
    waitFor(name, 600, function() return emu:read32(MAILBOX + 44) == 1 end)
    return emu:read32(MAILBOX + 40)
end

local function newGame()
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
end

local function hurt(mon)
    emu:write16(mon + MON_HP, emu:read16(mon + MON_MAX_HP) * 3 // 4)
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    call("ScriptGiveMon", scenario.player[1], scenario.player[2])
    for i, move in ipairs(MOVES) do call("SetMonMoveSlot", S.gPlayerParty, move, i - 1) end
    call("CreateScriptedWildMon", scenario.foe[1], scenario.foe[2], 0)
    for i = 0, 3 do call("SetMonMoveSlot", S.gEnemyParty, scenario.turns[1][2], i) end
    hurt(S.gPlayerParty)
    hurt(S.gEnemyParty)
    if scenario.sceneOff then
        local at = emu:read32(S.gSaveBlock2Ptr) + 0x15
        emu:write8(at, emu:read8(at) | 4)
    end
    emu:write32(S.gRngValue, BATTLE_SEED)
    battleStarted = true
    call("StartScriptedWildBattle")
    waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
end

---------------------------------------------------------------------------
-- Actions, through the ordinary battle menus
---------------------------------------------------------------------------
local function awaitingAction()
    return isCb2("BattleMainCB2")
        and emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseAction + 1
end

local function toActionMenu()
    for _ = 1, 100 do
        for _ = 1, 90 do
            if awaitingAction() then wait(30) return end
            coroutine.yield()
        end
        press(B, 1)
    end
    shot("no-action-menu")
    error("battle never asked for an action; last message: " .. lastMessage)
end

local function chooseMove(slot)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function()
        return emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseMove + 1
    end)
    press(LEFT) press(UP)
    if slot % 2 == 1 then press(RIGHT) end
    if slot >= 2 then press(DOWN) end
    press(A, 10)
end

local function setFoeMove(move)
    for i = 0, 3 do
        emu:write16(S.gBattleMons + BATTLE_MON_SIZE + BM_MOVES + 2 * i, move)
        emu:write8(S.gBattleMons + BATTLE_MON_SIZE + BM_PP + i, 10)
    end
end

local function state(n)
    log("turn", n, emu:read16(S.gBattleMons + BM_HP), emu:read16(S.gBattleMons + BATTLE_MON_SIZE + BM_HP),
        emu:read16(BLDCNT), emu:read16(BLDALPHA))
    shot("menu" .. n)
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    -- The stub carries the retail address of gMain; Switch builds place it elsewhere.
    for at = STUB, STUB + #CFG.stub - 4, 4 do
        if emu:read32(at) == 0x030030F0 then emu:write32(at, S.gMain) end
    end
    newGame()
    setBreakpoints()
    startBattle()
    toActionMenu()
    state(0)
    for n, turn in ipairs(scenario.turns) do
        setFoeMove(turn[2])
        chooseMove(turn[1])
        wait(30)
        toActionMenu()
        state(n)
    end
    setFoeMove(SPLASH)
    emu:write16(S.gBattleMons + BATTLE_MON_SIZE + BM_HP, 1)
    chooseMove(TKL)
    for _ = 1, 150 do
        if isCb2("CB2_Overworld") then break end
        press(B, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(240)
    shot("field")
    log("end", emu:read8(S.gBattleOutcome), emu:read16(BLDCNT), emu:read16(BLDALPHA))
end)

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    frame = frame + 1
    local ok, err = pcall(observe)
    if ok then ok, err = coroutine.resume(main) end
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
