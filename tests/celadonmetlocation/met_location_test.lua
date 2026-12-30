-- Summary-screen meeting-location test, autorun inside mGBA 0.11. run.py
-- prepends a CFG table (phase, symbols, stub bytes, map ids, log and shot
-- folder).
--
-- Game functions are only called to build the fixture (party, warps). The
-- summary screen is opened, paged and closed with button input. The memo text is
-- whatever the game hands to its text printer.
--
-- The script records what the game produced. run.py judges it.

local MAILBOX, STUB, SCRATCH = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, UP, DOWN = 1, 2, 8, 64, 128
local S, M = CFG.sym, CFG.map

local MON_DATA_OT_ID, MON_DATA_OT_NAME = 1, 7
local MON_DATA_MET_LOCATION, MON_DATA_MET_LEVEL, MON_DATA_MET_GAME = 35, 36, 37
local STARTMENU_POKEMON, STARTMENU_SAVE, QL_STATE_PLAYBACK = 1, 4, 2
local PARTY_SIZE, MON_SIZE = 6, 100

local out = assert(io.open(CFG.log, "w"))
local function log(key, value)
    out:write(key, "=", tostring(value), "\n")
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
local function sb1() return emu:read32(S.gSaveBlock1Ptr) end
local function map() return emu:read8(sb1() + 4) + 256 * emu:read8(sb1() + 5) end

local function check(ok, message)
    if not ok then
        emu:screenshot(CFG.dir .. "/failed.png")
        error(message)
    end
end

local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    check(false, string.format("timed out waiting for %s (callback2=%08x)", what, cb2()))
end

local function call(name, ...)
    local args = {...}
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    emu:write32(MAILBOX, S[name] + 1)
    for i = 1, 8 do emu:write32(MAILBOX + 4 * i, args[i] or 0) end
    emu:write32(MAILBOX + 36, emu:read32(S.gMain)) -- callback1 to restore
    emu:write32(MAILBOX + 44, 0)
    emu:write32(S.gMain, STUB + 1)
    waitFor(name, 600, function() return emu:read32(MAILBOX + 44) == 1 end)
    return emu:read32(MAILBOX + 40)
end

---------------------------------------------------------------------------
-- The text the game prints
---------------------------------------------------------------------------
local PUNCTUATION = {[0x00] = " ", [0x1B] = "e", [0xAB] = "!", [0xAC] = "?", [0xAD] = ".", [0xAE] = "-",
                     [0xB4] = "'", [0xB8] = ",", [0xBA] = "/", [0xF0] = ":", [0xFA] = " / ", [0xFB] = " / ",
                     [0xFE] = " / "}

local function decode(address)
    local text, i = {}, 0
    while i < 200 do
        local c = emu:read8(address + i)
        if c == 0xFF then break end
        if c == 0xFC then -- text control code: skip it and its arguments
            local code = emu:read8(address + i + 1)
            i = i + (code == 4 and 5 or (code == 7 or code == 9 or code == 10 or code == 15) and 2 or 3)
        elseif c == 0xF9 and emu:read8(address + i + 1) == 0x05 then
            text[#text + 1] = "Lv"
            i = i + 2
        else
            if c >= 0xA1 and c <= 0xAA then text[#text + 1] = string.char(48 + c - 0xA1)
            elseif c >= 0xBB and c <= 0xD4 then text[#text + 1] = string.char(65 + c - 0xBB)
            elseif c >= 0xD5 and c <= 0xEE then text[#text + 1] = string.char(97 + c - 0xD5)
            else text[#text + 1] = PUNCTUATION[c] or string.format("{%02x}", c) end
            i = i + 1
        end
    end
    return table.concat(text)
end

local memo = nil
local function watchMemo()
    emu:setBreakpoint(function()
        -- AddTextPrinterParameterized4's ninth argument is the string.
        local text = decode(emu:read32(emu:readRegister("sp") + 16))
        if text:find("nature", 1, true) then memo = text end
    end, S.AddTextPrinterParameterized4)
end

---------------------------------------------------------------------------
-- Field
---------------------------------------------------------------------------
local continued = false

local function idle()
    return isCb2("CB2_Overworld") and emu:read8(S.sLockFieldControls) == 0
        and emu:read8(S.gQuestLogState) < QL_STATE_PLAYBACK
end

local function settle()
    local calm = 0
    waitFor("field idle", 3000, function()
        calm = idle() and calm + 1 or 0
        return calm >= 40
    end)
end

local function toOverworld()
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
end

local function newGame()
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    toOverworld()
    settle()
end

local function continueGame()
    wait(700)
    log("load_status", emu:read16(S.gSaveFileStatus))
    emu:setBreakpoint(function() continued = true end, S.CB2_ContinueSavedGame)
    emu:setBreakpoint(function() continued = true end, S.CB2_EnterFieldFromQuestLog)
    for _ = 1, 1500 do
        if continued then break end
        press(A, 40)
    end
    check(continued, "Continue never ran")
    for _ = 1, 12 do press(B, 60) end
    toOverworld()
    settle()
end

local function warpTo(destination)
    call("SetWarpDestination", destination % 256, destination // 256, 0, 0xFFFFFFFF, 0xFFFFFFFF)
    call("DoWarp")
    wait(60)
    waitFor("warp", 1200, function() return map() == destination end)
    wait(180)
    settle()
end

local function openStartMenu(entry)
    press(START, 40)
    for _ = 1, 10 do
        if emu:read8(S.sStartMenuOrder + emu:read8(S.sStartMenuCursorPos)) == entry then return end
        press(DOWN, 15)
    end
    check(false, "start menu entry not found")
end

local function save()
    local counter = emu:read32(S.gSaveCounter)
    openStartMenu(STARTMENU_SAVE)
    press(A, 60)
    for _ = 1, 120 do
        if emu:read32(S.gSaveCounter) ~= counter and idle() then break end
        press(A, 40)
    end
    check(emu:read32(S.gSaveCounter) ~= counter, "the game did not save")
    wait(120)
    log("saved", 1)
end

---------------------------------------------------------------------------
-- The fixture and its stored fields
---------------------------------------------------------------------------
local function monAt(index) return S.gPlayerParty + MON_SIZE * index end

local function setByte(index, field, value)
    emu:write8(SCRATCH, value)
    call("SetMonData", monAt(index), field, SCRATCH)
end

local function get(index, field) return call("GetMonData3", monAt(index), field, 0) end

local function logStored(prefix)
    log(prefix .. "count", emu:read8(S.gPlayerPartyCount))
    for index = 0, PARTY_SIZE - 1 do
        local name = {}
        call("GetMonData3", monAt(index), MON_DATA_OT_NAME, SCRATCH)
        for i = 0, 7 do name[#name + 1] = string.format("%02x", emu:read8(SCRATCH + i)) end
        local raw = {}
        for i = 0, MON_SIZE - 1 do raw[#raw + 1] = string.format("%02x", emu:read8(monAt(index) + i)) end
        log(prefix .. "fields_" .. index, string.format("loc:%d level:%d game:%d otid:%08x otname:%s",
            get(index, MON_DATA_MET_LOCATION) & 0xFF, get(index, MON_DATA_MET_LEVEL) & 0xFF,
            get(index, MON_DATA_MET_GAME) & 0xFF, get(index, MON_DATA_OT_ID), table.concat(name)))
        log(prefix .. "raw_" .. index, table.concat(raw))
    end
end

---------------------------------------------------------------------------
-- The summary screen
---------------------------------------------------------------------------
local function waitMemo(what)
    waitFor(what, 900, function() return memo ~= nil end)
    wait(90)
end

-- Open the first party member's summary, page down through the party, close.
local function viewParty(label)
    openStartMenu(STARTMENU_POKEMON)
    press(A, 120)
    press(A, 60) -- the first Pokemon's action list, cursor on SUMMARY
    memo = nil
    press(A, 10)
    for index = 0, PARTY_SIZE - 1 do
        waitMemo(label .. " memo " .. index)
        log(label .. "_memo_" .. index, memo)
        emu:screenshot(string.format("%s/%s-%d.png", CFG.dir, label, index))
        if index < PARTY_SIZE - 1 then
            memo = nil
            press(DOWN, 10)
        end
    end
    for _ = 1, 8 do
        if idle() then break end
        press(B, 90)
    end
    settle()
    log(label .. "_map", map())
end

---------------------------------------------------------------------------
-- Phases
---------------------------------------------------------------------------
local PHASES = {}

-- A new game. Every Pokemon is given in Celadon Mansion, so the game itself
-- records CELADON CITY; the other cases then differ from it in one field.
function PHASES.make()
    newGame()
    warpTo(M.ROOF_ROOM)
    call("FlagSet", CFG.partyFlag) -- puts POKeMON in the Start menu
    call("ZeroPlayerPartyMons")
    for _, species in ipairs({133, 137, 16, 63, 151, 25}) do call("ScriptGiveMon", species, 25, 0) end
    -- 0: met here, own trainer.  1: met here, another trainer's name.
    for i, byte in ipairs({0xC9, 0xCE, 0xC2, 0xBF, 0xCC, 0xFF, 0xFF, 0xFF}) do
        emu:write8(SCRATCH + i - 1, byte) -- "OTHER"
    end
    call("SetMonData", monAt(1), MON_DATA_OT_NAME, SCRATCH)
    setByte(2, MON_DATA_MET_LOCATION, CFG.palletTown) -- 2: unaffected location
    setByte(3, MON_DATA_MET_LOCATION, 0xFE)          -- 3: in-game trade origin
    setByte(4, MON_DATA_MET_LOCATION, 0xFF)          -- 4: fateful encounter origin
    setByte(5, MON_DATA_MET_LEVEL, 0)                -- 5: hatched here
    warpTo(M.CITY)
    logStored("")
    save()
end

-- Outside, then inside (ground floor, fifth floor, roof, elevator), then
-- outside again. The summary is closed before every map change.
function PHASES.view()
    continueGame()
    check(map() == M.CITY, "not in Celadon City")
    logStored("before_")
    watchMemo()
    viewParty("outside")
    for _, place in ipairs({"F1", "F5", "ROOF", "ELEVATOR"}) do
        warpTo(M[place])
        viewParty(place)
    end
    viewParty("ELEVATORreopen")
    warpTo(M.CITY)
    viewParty("outsideagain")
    warpTo(M.F1) -- leave the save inside the store
    viewParty("F1again")
    logStored("after_")
    save()
end

-- A fresh process continues the save written inside the store.
function PHASES.reload()
    continueGame()
    check(map() == M.F1, "not in the Department Store")
    logStored("")
    watchMemo()
    viewParty("reloaded")
end

local main = coroutine.create(function()
    wait(1)
    PHASES[CFG.phase]()
end)

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
