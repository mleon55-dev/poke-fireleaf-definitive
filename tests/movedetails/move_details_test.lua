-- Move-detail display and battle-rule test, autorun inside mGBA 0.11. run.py
-- prepends a CFG table (log, dir, symbol addresses, stub bytes) before launch.
-- Each run starts a new game with no save file. Test state is created by
-- calling the game's own functions.

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, START, RIGHT, DOWN = 1, 2, 8, 16, 128
local SNORLAX, MACHAMP, GULPIN, BLISSEY = 143, 68, 367, 242
local POUND, TACKLE, SWIFT, SPLASH, VITAL_THROW, STOCKPILE, SPIT_UP = 1, 33, 129, 150, 233, 254, 255
local PARTY_MON_SIZE, BATTLE_MON_SIZE = 100, 0x58
local MOVES, STAGES, PP, HP, MAX_HP = 0x0C, 0x18, 0x24, 0x28, 0x2C
local STAGE_ACC, STAGE_EVASION = 6, 7
local TRIALS = 24
local S = CFG.sym

local out = assert(io.open(CFG.log, "w"))
local function log(...)
    out:write(table.concat({...}, "|"), "\n")
    out:flush()
end

local function wait(n)
    for _ = 1, n do coroutine.yield() end
end

local function press(key, after)
    emu:setKeys(key)
    wait(3)
    emu:setKeys(0)
    wait(after or 12)
end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    emu:screenshot(CFG.dir .. "/timeout.png")
    error(string.format("timed out waiting for %s (callback2=%08x)", what, cb2()))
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

-- Decode the digits and hyphens of a game string; spacing is ignored.
local function text(address)
    local s = ""
    for i = 0, 7 do
        local c = emu:read8(address + i)
        if c == 0xFF then break end
        if c >= 0xA1 and c <= 0xAA then s = s .. string.char(c - 0xA1 + 48)
        elseif c == 0xAE then s = s .. "-" end
    end
    return s
end

-- Record what each move-detail screen hands to the text printer. A move is
-- identified by the address of the description printed with its numbers.
local screen, shown = nil, {}

local function setPrintBreakpoints()
    emu:setBreakpoint(function()
        local x, y = emu:readRegister("r2"), emu:readRegister("r3")
        if screen == "summary" and x == 57 and (y == 1 or y == 15) then
            shown[y == 1 and "power" or "accuracy"] = text(emu:read32(emu:readRegister("sp") + 8))
        end
    end, S.AddTextPrinterParameterized3)
    emu:setBreakpoint(function()
        local x, y = emu:readRegister("r2"), emu:readRegister("r3")
        local sp = emu:readRegister("sp")
        local str = emu:read32(sp + 16)
        if screen == "summary" and x == 7 and y == 42 then
            shown.description = str
        elseif screen == "relearner" then
            if x == 1 and y == 4 then shown.power = text(str)
            elseif x == 1 and y == 18 then shown.accuracy = text(str)
            elseif x == 1 and y == 0 then shown.description = str end
        end
    end, S.AddTextPrinterParameterized4)
end

local function capture(name)
    if not (shown.power and shown.accuracy and shown.description) then return false end
    wait(20)
    emu:screenshot(string.format("%s/%s_%08x.png", CFG.dir, name, shown.description))
    log("shown", name, shown.description, shown.power, shown.accuracy)
    return true
end

local function mon(slot) return S.gPlayerParty + slot * PARTY_MON_SIZE end

local function setMoves(slot, moves)
    for i = 1, 4 do call("SetMonMoveSlot", mon(slot), moves[i], i - 1) end
end

local function summaryScreen()
    screen, shown = "summary", {}
    call("ShowPokemonSummaryScreen", S.gPlayerParty, 0, 2, S.CB2_ReturnToField + 1, 0)
    wait(200)
    press(RIGHT, 90) -- skills page
    press(RIGHT, 90) -- moves page
    press(A, 90)     -- move details
    for row = 1, 4 do
        if not capture("summary") then log("error", "no summary text on row " .. row) end
        shown = {}
        if row < 4 then press(DOWN, 45) end
    end
    screen = nil
    for _ = 1, 4 do
        if isCb2("CB2_Overworld") then break end
        press(B, 150)
    end
    waitFor("overworld after summary", 900, function() return isCb2("CB2_Overworld") end)
end

local function relearnerScreen(slot)
    screen, shown = "relearner", {}
    emu:write16(S.gSpecialVar_0x8004, slot)
    emu:write32(S.gMain + 4, S.CB2_MoveRelearner_Init + 1)
    emu:write8(S.gMain + 0x438, 0)
    wait(200)
    local seen = {}
    for _ = 1, 20 do
        if shown.description and not seen[shown.description] then
            seen[shown.description] = true
            capture("relearner")
        end
        shown = {}
        press(DOWN, 45)
    end
    screen = nil
end

local function foe(field) return S.gBattleMons + BATTLE_MON_SIZE + field end
local function mine(field) return S.gBattleMons + field end

local function atActionMenu()
    return isCb2("BattleMainCB2") and emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseAction + 1
end

local function toActionMenu()
    for _ = 1, 400 do
        if atActionMenu() then return end
        press(B, 8)
    end
    error("battle never returned to the action menu")
end

-- One turn using the move in the given slot. Returns the damage dealt.
local function turn(slot, accStage, evasionStage)
    for i = 0, 3 do
        emu:write16(foe(MOVES + 2 * i), SPLASH)
        emu:write8(foe(PP + i), 30)
        emu:write8(mine(PP + i), 10)
    end
    emu:write16(foe(HP), emu:read16(foe(MAX_HP)))
    emu:write16(mine(HP), emu:read16(mine(MAX_HP)))
    emu:write8(mine(STAGES + STAGE_ACC), accStage)
    emu:write8(foe(STAGES + STAGE_EVASION), evasionStage)
    press(A, 20)
    waitFor("move menu", 600, function()
        return emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseMove + 1
    end)
    emu:write8(S.gMoveSelectionCursor, slot)
    press(A, 30)
    toActionMenu()
    return emu:read16(foe(MAX_HP)) - emu:read16(foe(HP))
end

local function battle()
    call("ZeroPlayerPartyMons")
    call("ScriptGiveMon", MACHAMP, 30)
    setMoves(0, {VITAL_THROW, POUND, STOCKPILE, SPIT_UP})
    call("CreateScriptedWildMon", BLISSEY, 100, 0)
    call("StartScriptedWildBattle")
    waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
    toActionMenu()
    -- Accuracy -6 against evasion +6: a 100% move lands about one time in three.
    for _, case in ipairs({{"vitalthrow", 0}, {"pound", 1}}) do
        local hits = 0
        for _ = 1, TRIALS do
            if turn(case[2], 0, 12) > 0 then hits = hits + 1 end
        end
        log("hits", case[1], hits, TRIALS)
    end
    log("spitup", 0, turn(3, 6, 6))
    for count = 1, 3 do
        for _ = 1, count do turn(2, 6, 6) end
        log("spitup", count, turn(3, 6, 6))
    end
end

local function main()
    -- With no save file, play through the title screen and opening speech.
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
    setPrintBreakpoints()

    call("ZeroPlayerPartyMons")
    for _, species in ipairs({SNORLAX, MACHAMP, GULPIN}) do
        call("ScriptGiveMon", species, 100)
    end
    setMoves(0, {VITAL_THROW, SPIT_UP, TACKLE, SWIFT})
    setMoves(1, {SPLASH, SPLASH, SPLASH, SPLASH})
    setMoves(2, {SPLASH, SPLASH, SPLASH, SPLASH})
    summaryScreen()
    relearnerScreen(1)
    relearnerScreen(2)

    -- A fresh field for the battle: the relearner was entered without a script.
    emu:write32(S.gMain + 4, S.CB2_ReturnToField + 1)
    emu:write8(S.gMain + 0x438, 0)
    waitFor("overworld after relearner", 900, function() return isCb2("CB2_Overworld") end)
    wait(120)
    battle()
    log("finished")
end

local co = coroutine.create(function()
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    local ok, err = pcall(main)
    if not ok then log("error", tostring(err)) end
    log("done")
end)

callbacks:add("frame", function()
    if coroutine.status(co) ~= "dead" then assert(coroutine.resume(co)) end
end)
