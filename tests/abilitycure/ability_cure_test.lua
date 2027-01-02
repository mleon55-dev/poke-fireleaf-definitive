-- Status-curing Ability on entry, autorun inside mGBA 0.11. run.py prepends a CFG
-- table (scenario, symbols, stub bytes, log and screenshot folder).
--
-- Only setup (new game, party, wild battle) calls game functions. The battle then
-- runs through its normal intro, switch and replacement paths on button presses.
-- The script runs the same inputs on every ROM and only records what happened;
-- run.py judges the log.
--
-- Records, one per line:
--   msg|frame|text                     each new battle message
--   move|battlers...|rng               as HandleAction_UseMove starts (breakpoint)
--   menu|battlers...|rng               each time the game asks the player to act
--   rand|caller                        each Random() call made by game logic
--   cursor|site|flag|before|after      each EarthBrown cure helper call in a link case
-- "battlers" is battler|species|status1|ability|item for battler 0, then 1.

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, RIGHT, LEFT, UP, DOWN, START = 1, 2, 16, 32, 64, 128, 8
local S = CFG.sym

local RATTATA, PERSIAN, PORYGON = 19, 53, 137
local TACKLE, SPLASH = 33, 150
local CHERI = 133
local PARALYSIS, BURN = 0x40, 0x10
local MON_DATA_STATUS, MON_DATA_HP, MON_DATA_HELD = 55, 57, 12
local FLAG_SYS_POKEMON_GET = 0x828
local BATTLE_TYPE_LINK = 1 << 1
local MON_SIZE, BATTLE_MON_SIZE = 100, 0x58

local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

-- party: {species, level, status=, hp=, held=}. foe: {species, level, status=, move=}.
-- steps: what to do at each action menu, in order. "run" ends the battle.
local RATTATA_LEAD = {RATTATA, 5}
local FRAIL_LEAD = {RATTATA, 5, hp = 1}
local PAR_PERSIAN = {PERSIAN, 50, status = PARALYSIS}
local PAR_PORYGON = {PORYGON, 70, status = PARALYSIS}
local FOE = {PERSIAN, 20, move = SPLASH}
local FOE_HITS = {PERSIAN, 20, move = TACKLE}

local SCENARIOS = {
    ["lead"] = {party = {PAR_PERSIAN}, foe = FOE, steps = {"move", "run"}},
    ["faint"] = {party = {FRAIL_LEAD, PAR_PERSIAN}, foe = FOE_HITS, steps = {"faint", "move", "run"}},
    ["switch"] = {party = {RATTATA_LEAD, PAR_PERSIAN}, foe = FOE, steps = {"switch", "move", "run"}},
    ["trace-lead"] = {party = {PAR_PORYGON}, foe = FOE, steps = {"move", "run"}},
    ["trace-faint"] = {party = {FRAIL_LEAD, PAR_PORYGON}, foe = FOE_HITS, steps = {"faint", "move", "run"}},
    ["trace-switch"] = {party = {RATTATA_LEAD, PAR_PORYGON}, foe = FOE, steps = {"switch", "move", "run"}},
    ["foe-lead"] = {party = {{PERSIAN, 50}}, foe = {PERSIAN, 20, move = SPLASH, status = PARALYSIS},
                    steps = {"move", "run"}},
    ["faint-berry"] = {party = {FRAIL_LEAD, {PERSIAN, 50, status = PARALYSIS, held = CHERI}}, foe = FOE_HITS,
                       steps = {"faint", "move", "run"}},
    -- Controls: the Ability on the field does not cure this status.
    ["control-faint"] = {party = {FRAIL_LEAD, {PERSIAN, 50, status = BURN}}, foe = FOE_HITS,
                         steps = {"faint", "move", "run"}},
    ["control-trace"] = {party = {RATTATA_LEAD, PAR_PORYGON}, foe = {RATTATA, 20, move = SPLASH},
                         steps = {"switch", "move", "run"}},
}
-- The same fixtures with the battle flagged as a link battle while Pokemon enter.
for _, name in ipairs({"lead", "faint", "switch", "trace-lead", "trace-faint", "trace-switch"}) do
    local copy = {link = true}
    for k, v in pairs(SCENARIOS[name]) do copy[k] = v end
    SCENARIOS["link-" .. name] = copy
end

local scenario = assert(SCENARIOS[CFG.scenario], "unknown scenario")

local out = assert(io.open(CFG.log, "w"))
local function log(...)
    out:write(table.concat({...}, "|"), "\n")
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

local shots = 0
local function shot(name)
    shots = shots + 1
    emu:screenshot(string.format("%s/%02d-%s.png", CFG.dir, shots, name))
end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

---------------------------------------------------------------------------
-- Battle messages
---------------------------------------------------------------------------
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

local battleStarted, lastMessage, cureShot = false, "", nil
local function watchMessages()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", frame, text)
        if text:find("cured") then cureShot = frame + 170 end
    end
    if cureShot == frame then
        shot("cure-message")
        cureShot = nil
    end
end

local function state(kind)
    local fields = {kind}
    for battler = 0, 1 do
        local mon = S.gBattleMons + BATTLE_MON_SIZE * battler
        for _, value in ipairs({battler, emu:read16(mon), emu:read32(mon + 0x4C),
                                emu:read8(mon + 0x20), emu:read16(mon + 0x2E)}) do
            fields[#fields + 1] = tostring(value)
        end
    end
    fields[#fields + 1] = string.format("%08x", emu:read32(S.gRngValue))
    return fields
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function setLinkFlag(on)
    local flags = emu:read32(S.gBattleTypeFlags)
    emu:write32(S.gBattleTypeFlags, on and (flags | BATTLE_TYPE_LINK) or (flags & ~BATTLE_TYPE_LINK))
end

-- The cure helpers must not touch the script cursor in a link battle. During
-- each flagged call the cursor holds a marker, so any write is seen even if the
-- old value and the new one happen to match. The old value is put back when the
-- call returns. CFG.helpers and CFG.returns are empty on ROMs without helpers.
local MARKER = 0x0BADC0DE
local pending
local function watchCursor()
    local outer = {}
    for _, address in ipairs(CFG.returns) do outer[address] = true end
    for _, helper in ipairs(CFG.helpers) do
        emu:setBreakpoint(function()
            local site = emu:readRegister("lr") & ~1
            -- A helper calling the other one is part of the outer call.
            if not battleStarted or not outer[site] then return end
            local flag = (emu:read32(S.gBattleTypeFlags) & BATTLE_TYPE_LINK) ~= 0 and 1 or 0
            pending = {site = site, flag = flag, before = emu:read32(S.gBattlescriptCurrInstr)}
            emu:write32(S.gBattlescriptCurrInstr, MARKER)
        end, helper)
    end
    for _, address in ipairs(CFG.returns) do
        emu:setBreakpoint(function()
            if not pending or pending.site ~= address then return end
            local after = emu:read32(S.gBattlescriptCurrInstr)
            log("cursor", string.format("%08x", address), pending.flag,
                string.format("%08x", pending.before), string.format("%08x", after))
            if after == MARKER then emu:write32(S.gBattlescriptCurrInstr, pending.before) end
            pending = nil
        end, address)
    end
end

local function setBreakpoints()
    -- The two VBlank callers advance the RNG every frame and are left out, so
    -- what remains is what the game's logic consumed, whatever the frame count.
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local caller = emu:readRegister("lr") & ~1
        for _, range in ipairs(CFG.vblank) do
            if caller >= range[1] and caller < range[2] then return end
        end
        log("rand", string.format("%08x", caller))
    end, S.Random)
    emu:setBreakpoint(function()
        if not battleStarted then return end
        if scenario.link then setLinkFlag(false) end
        local fields = state("move")
        local turn = emu:read8(S.gCurrentTurnActionNumber)
        table.insert(fields, 2, tostring(emu:read8(S.gBattlerByTurnOrder + turn)))
        log(table.unpack(fields))
    end, S.HandleAction_UseMove)
    if scenario.link then
        watchCursor()
        -- Entry code then sees a link battle. The flag is cleared before any
        -- controller command, which would otherwise wait for a link partner,
        -- and so is set only while no command is running.
        local function arm()
            if battleStarted and emu:read32(S.gBattleControllerExecFlags) == 0 then setLinkFlag(true) end
        end
        local function disarm() if battleStarted then setLinkFlag(false) end end
        for _, name in ipairs({"TryDoEventsBeforeFirstTurn", "Cmd_switchineffects", "HandleFaintedMonActions"}) do
            emu:setBreakpoint(arm, S[name])
        end
        for _, name in ipairs({"PrepareBufferDataTransfer", "HandleTurnActionSelectionState"}) do
            emu:setBreakpoint(disarm, S[name])
        end
    end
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

local scratch

local function set(mon, field, value)
    emu:write32(scratch, value)
    call("SetMonData", mon, field, scratch)
end

local function newGame()
    -- With no save file, play through the title screen and opening speech.
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
    scratch = call("Alloc", 0x40)
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    for slot, mon in ipairs(scenario.party) do
        call("ScriptGiveMon", mon[1], mon[2])
        local address = S.gPlayerParty + MON_SIZE * (slot - 1)
        call("SetMonMoveSlot", address, SPLASH, 0)
        if mon.status then set(address, MON_DATA_STATUS, mon.status) end
        if mon.hp then set(address, MON_DATA_HP, mon.hp) end
        if mon.held then set(address, MON_DATA_HELD, mon.held) end
    end
    local foe = scenario.foe
    call("CreateScriptedWildMon", foe[1], foe[2], 0)
    for i = 0, 3 do call("SetMonMoveSlot", S.gEnemyParty, foe.move, i) end
    if foe.status then set(S.gEnemyParty, MON_DATA_STATUS, foe.status) end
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

-- B advances any message that waits for a button.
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

local function chooseMove()
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function()
        return emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseMove + 1
    end)
    press(LEFT) press(UP) press(A, 10)
end

local function pickSecond()
    waitFor("party menu", 900, function() return isCb2("CB2_UpdatePartyMenu") end)
    wait(90)
    press(RIGHT, 30)
    if emu:read8(S.gPartyMenu + 9) ~= 1 then error("cursor not on the second Pokemon") end
    press(A, 40) -- actions
    press(A, 10) -- send it out
end

local STEPS = {}

function STEPS.move()
    chooseMove()
    wait(30)
end

function STEPS.switch()
    press(LEFT) press(UP) press(DOWN) press(A)
    pickSecond()
    wait(30)
end

-- The lead faints to this turn's hit and the second Pokemon replaces it.
function STEPS.faint()
    chooseMove()
    -- "fainted!" waits for a button. Never press B once the Yes/No box can be up.
    for _ = 1, 20 do
        if lastMessage:find("Use next") then break end
        if lastMessage:find("fainted") then press(B, 60) else wait(60) end
    end
    waitFor("the next-Pokemon prompt", 600, function() return lastMessage:find("Use next") end)
    wait(90)
    press(A, 10) -- Yes
    pickSecond()
    wait(30)
end

local function run()
    for _ = 1, 8 do
        press(LEFT) press(UP) press(DOWN) press(RIGHT) press(A, 30)
        for _ = 1, 100 do
            if isCb2("CB2_Overworld") then break end
            if awaitingAction() then break end
            press(B, 20)
        end
        if isCb2("CB2_Overworld") then break end
        wait(30)
    end
    waitFor("overworld after running", 3000, function() return isCb2("CB2_Overworld") end)
    wait(120)
    local fields = {"end", tostring(emu:read8(S.gBattleOutcome))}
    for slot = 0, #scenario.party - 1 do
        fields[#fields + 1] = tostring(emu:read32(S.gPlayerParty + MON_SIZE * slot + 80))
    end
    log(table.unpack(fields))
    shot("after")
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    startBattle()
    for index, step in ipairs(scenario.steps) do
        toActionMenu()
        log(table.unpack(state("menu")))
        shot("menu" .. index)
        if step == "run" then run() else STEPS[step]() end
    end
end)

local finished = false
log("started", "1")
callbacks:add("frame", function()
    if finished then return end
    frame = frame + 1
    watchMessages()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", tostring(err)) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        battleStarted = false -- the breakpoints stay set; nothing may follow "done"
        log("done", "1")
    end
end)
