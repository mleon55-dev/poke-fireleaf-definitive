-- The trainer AI's record of the player's Ability after Intimidate, autorun
-- inside mGBA 0.11. run.py prepends a CFG table (session, rows, symbols, stub
-- bytes, log and screenshot folder).
--
-- Fixture: a new game with no save file and a trainer battle. The trainer's
-- table entry is patched in the emulator's copy of the ROM to read its party
-- from EWRAM, with AI flags 7 and no items. The party comes from ScriptGiveMon
-- and SetMonMoveSlot. Intimidate and Trace activate in the game's own code.
--
-- A savestate is taken as the player's Pokemon is sent out, before any switch-in
-- Ability. Each row loads it and reads the normal AI decision. A row with
-- "mons" writes battle state as BattleAI_SetupAIData is entered, after the
-- switch-in Abilities have run. A "switchin" session instead plays a turn in
-- which the player knocks out the foe's lead.
--
-- Controlled RNG, written to gRngValue as Random() is entered, unless the row is
-- "unforced":
--   BattleAI_SetupAIData          the doubles target flank (row.target)
--   Cmd_get_ability               the species guess for a two-Ability target
--   Cmd_if_random_less_than       255, so no "less than" branch is taken
--   BattleAI_ChooseMoveOrAction   0, so a tie takes the lowest move slot
--
-- Records, one per line:
--   row|name
--   decide|battler|score0|score1|score2|score3|target|player-side history|foe-side history
--   mon|battler|species|ability|attack stage
--   chosen|battler|move
--   msg|text

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local FLAG_SYS_POKEMON_GET = 0x828
local TRAINER_SIZE, TRAINER_MON_SIZE = 0x28, 16
local BATTLE_MON_SIZE = 0x58
local MOVES, ATTACK_STAGE, ABILITY, TYPE1, TYPE2 = 0x0C, 0x19, 0x20, 0x21, 0x22
local AI_STRUCT, AI_HISTORY = 0x14, 0x18 -- pointers in struct BattleResources
local HISTORY_ABILITIES = 0x20           -- in struct BattleHistory
local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

local out = assert(io.open(CFG.log, "w"))
local function log(...)
    local fields = {...}
    for i, v in ipairs(fields) do fields[i] = tostring(v) end
    out:write(table.concat(fields, "|"), "\n")
    out:flush()
end

local function wait(n)
    for _ = 1, n do coroutine.yield() end
end

local function press(key, after)
    emu:setKeys(key)
    wait(3)
    emu:setKeys(0)
    wait(after or 20)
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

local battleStarted, lastMessage = false, ""
local function watchMessages()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", text)
    end
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local battlers = CFG.double and 4 or 2
local aiBattlers = CFG.double and {1, 3} or {1}
local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end

local row, applied, decided = nil, false, {}

local function applyRow(spec)
    for battler, state in pairs(spec.mons or {}) do
        if state.species then emu:write16(mon(battler, 0), state.species) end
        if state.ability then emu:write8(mon(battler, ABILITY), state.ability) end
        if state.types then
            emu:write8(mon(battler, TYPE1), state.types[1])
            emu:write8(mon(battler, TYPE2), state.types[2])
        end
        if state.moves then
            for slot = 1, 4 do emu:write16(mon(battler, MOVES + 2 * (slot - 1)), state.moves[slot] or 0) end
        end
    end
end

local function within(address, range) return address >= range[1] and address < range[2] end

-- Make the next Random() return value: the inverse of ISO_RANDOMIZE1.
local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local function resource(offset) return emu:read32(emu:read32(S.gBattleResources) + offset) end

local function setBreakpoints()
    emu:setBreakpoint(function()
        if not row or applied then return end
        applyRow(row)
        applied = true
    end, S.BattleAI_SetupAIData)

    emu:setBreakpoint(function()
        if not row then return end
        local caller = emu:readRegister("lr") & ~1
        local sites = CFG.sites
        if within(caller, sites.BattleAI_ChooseMoveOrAction) then
            if not row.unforced then force(0) end
            local ai, history = resource(AI_STRUCT), resource(AI_HISTORY)
            local battler = emu:read8(S.gActiveBattler)
            local scores = {}
            for slot = 0, 3 do scores[#scores + 1] = emu:read8(ai + 4 + slot) end
            log("decide", battler, scores[1], scores[2], scores[3], scores[4], emu:read8(S.gBattlerTarget),
                emu:read8(history + HISTORY_ABILITIES), emu:read8(history + HISTORY_ABILITIES + 1))
            for i = 0, battlers - 1 do
                log("mon", i, emu:read16(mon(i, 0)), emu:read8(mon(i, ABILITY)), emu:read8(mon(i, ATTACK_STAGE)))
            end
            decided[battler] = true
        elseif row.unforced then
            return
        elseif within(caller, sites.BattleAI_SetupAIData) then
            force(row.target or 0)
        elseif within(caller, sites.Cmd_get_ability) then
            force(1)
        elseif within(caller, sites.Cmd_if_random_less_than) then
            force(255)
        end
    end, S.Random)
end

---------------------------------------------------------------------------
-- Setup
---------------------------------------------------------------------------
local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    emu:screenshot(CFG.dir .. "/timeout.png")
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
    -- With no save file, play through the title screen and opening speech.
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
end

local function patchTrainer()
    for i, member in ipairs(CFG.foes) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, member.level)
        emu:write16(at + 4, member.species)
        for move = 1, 4 do emu:write16(at + 6 + 2 * (move - 1), member.moves[move] or 0) end
    end
    local entry = S.gTrainers + TRAINER_SIZE * CFG.trainer
    local function patch(offset, value)
        emu.memory.cart0:write8(entry - 0x08000000 + offset, value)
        assert(emu:read8(entry + offset) == value, "trainer patch did not take")
    end
    assert(emu:read8(entry + 0x18) == (CFG.double and 1 or 0), "wrong kind of trainer")
    patch(0x00, 1) -- F_TRAINER_PARTY_CUSTOM_MOVESET
    for i = 0, 7 do patch(0x10 + i, 0) end -- items
    for i = 0, 3 do patch(0x1C + i, (7 >> (8 * i)) & 0xFF) end -- aiFlags
    patch(0x20, #CFG.foes)
    for i = 0, 3 do patch(0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    for _, member in ipairs(CFG.players) do call("ScriptGiveMon", member.species, member.level, 0) end
    for slot, member in ipairs(CFG.players) do
        for i = 1, 4 do
            call("SetMonMoveSlot", S.gPlayerParty + (slot - 1) * 100, member.moves[i] or 0, i - 1)
        end
    end
    patchTrainer()
    emu:write16(S.gTrainerBattleOpponent_A, CFG.trainer)
    emu:write32(S.gRngValue, BATTLE_SEED)
    battleStarted = true
    call("StartTrainerBattle")
    waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
end

---------------------------------------------------------------------------
-- Actions
---------------------------------------------------------------------------
local function controller(battler, name)
    return emu:read32(S.gBattlerControllerFuncs + 4 * battler) == S[name] + 1
end

-- B advances any message that waits for a button and does nothing on the
-- action menu.
local function advanceUntil(what, predicate)
    for _ = 1, 100 do
        for _ = 1, 90 do
            if predicate() then return end
            coroutine.yield()
        end
        press(B, 1)
    end
    emu:screenshot(CFG.dir .. "/timeout.png")
    error(string.format("timed out waiting for %s (message=%s)", what, lastMessage))
end

local function chooseFirstMove()
    advanceUntil("action menu", function()
        return isCb2("BattleMainCB2") and controller(0, "HandleInputChooseAction")
    end)
    wait(30)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(0, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    press(A, 10)
end

local function awaitDecisions()
    advanceUntil("AI decision", function()
        for _, battler in ipairs(aiBattlers) do
            if not decided[battler] then return false end
        end
        return true
    end)
    wait(40) -- the choice reaches gChosenMoveByBattler on a later frame
    for _, battler in ipairs(aiBattlers) do
        log("chosen", battler, emu:read16(S.gChosenMoveByBattler + 2 * battler))
    end
    emu:screenshot(CFG.dir .. "/" .. row.name .. ".png")
end

local function newRow(spec)
    row, applied, decided = spec, false, {}
    log("row", spec.name)
end

---------------------------------------------------------------------------
-- Sessions
---------------------------------------------------------------------------
local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    startBattle()
    advanceUntil("send out", function() return lastMessage:find("^Go!") ~= nil end)
    if CFG.switchin then
        newRow(CFG.rows[1])
        awaitDecisions()
        chooseFirstMove()
        newRow(CFG.rows[2])
        awaitDecisions()
    else
        local state = emu:saveStateBuffer()
        assert(state and #state > 0, "no savestate")
        for _, spec in ipairs(CFG.rows) do
            assert(emu:loadStateBuffer(state), "savestate did not load")
            lastMessage = ""
            newRow(spec)
            awaitDecisions()
        end
    end
end)

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    watchMessages()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
