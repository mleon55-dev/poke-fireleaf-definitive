-- Altering Cave encounter test, autorun inside mGBA 0.11. run.py prepends a CFG
-- table (phase, options, symbols, stub bytes, map ids, log and shot folder).
--
-- Encounters come from walking with button input. The controlled values are
-- three Random() results, replaced right after the call returns: the 0-99 land
-- slot roll, the level roll and the held item roll. Game functions are called to
-- build a starting state (party, warp, flags), to run the Mystery Event script
-- and to read results. The encounter tables are also read straight from the ROM.

-- Unused top of EWRAM. run.py checks that no symbol starts at or above STUB.
local MAILBOX, STUB, RANGE_ENTRY, MARKERS = 0x0203FC00, 0x0203FD00, 0x0203FDF0, 0x0203FE00
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S, M, O = CFG.sym, CFG.map, CFG.opts

local MEWTWO, MASTER_BALL, MOVE_PSYCHIC, MOVE_SURF = 150, 1, 94, 57
local MON_DATA_SPECIES, MON_DATA_LEVEL = 11, 56
local VAR_ALTERING_CAVE_WILD_SET = 0x4024
local STARTMENU_SAVE, QL_STATE_PLAYBACK, SURFING = 4, 2, 8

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
local function inBattle() return (emu:read8(S.gMain + 0x439) & 2) ~= 0 end

local function sb1() return emu:read32(S.gSaveBlock1Ptr) end
local function s16(address)
    local v = emu:read16(address)
    return v >= 0x8000 and v - 0x10000 or v
end
local function pos() return s16(sb1()), s16(sb1() + 2) end
local function map() return emu:read8(sb1() + 4) + 256 * emu:read8(sb1() + 5) end
local function at() local x, y = pos() return string.format("%d,%d", x, y) end
local function surfing() return emu:read8(S.gPlayerAvatar) & SURFING ~= 0 end

local function check(ok, message)
    if not ok then
        emu:screenshot(CFG.dir .. "/failed.png")
        error(message .. " (player " .. at() .. " map " .. map() .. ")")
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

local function selection() return call("VarGet", VAR_ALTERING_CAVE_WILD_SET) & 0xFFFF end

---------------------------------------------------------------------------
-- The controlled rolls
---------------------------------------------------------------------------
local forced, forcedLevel, forcedHeld, rolls = nil, nil, nil, 0

local function watchRolls()
    emu:setBreakpoint(function()
        rolls = rolls + 1
        if forced then emu:writeRegister("r0", forced) end
    end, CFG.rollAddress)
    emu:setBreakpoint(function()
        if forcedLevel then emu:writeRegister("r0", forcedLevel) end
    end, CFG.levelAddress)
    emu:setBreakpoint(function()
        if forcedHeld then emu:writeRegister("r0", forcedHeld) end
    end, CFG.heldAddress)
end

---------------------------------------------------------------------------
-- The linked encounter tables
---------------------------------------------------------------------------
-- The cave's land info pointers, in the order the game would index them.
local function caveInfos()
    local found = {}
    local address = S.gWildMonHeaders
    for _ = 1, 600 do
        local group, number = emu:read8(address), emu:read8(address + 1)
        if group == 0xFF and number == 0xFF then break end
        if group + 256 * number == M.CAVE then found[#found + 1] = emu:read32(address + 4) end
        address = address + 20
    end
    return found
end

local function logTables()
    local infos = caveInfos()
    log("tables", #infos)
    for k, info in ipairs(infos) do
        local mons = emu:read32(info + 4)
        local slots = {}
        for slot = 0, 11 do
            local entry = mons + 4 * slot
            slots[#slots + 1] = string.format("%d-%d:%d", emu:read8(entry), emu:read8(entry + 1), emu:read16(entry + 2))
        end
        log("table_" .. (k - 1), emu:read8(info) .. " " .. table.concat(slots, " "))
    end
end

-- Every level ChooseWildMonLevel can give for one table entry.
local function levelsOf(entry)
    local seen, list = {}, {}
    for _, roll in ipairs({0, 1, 2, 3, 65535}) do
        forcedLevel = roll
        local level = call("ChooseWildMonLevel", entry) & 0xFF
        if not seen[level] then seen[level], list[#list + 1] = true, level end
    end
    forcedLevel = nil
    table.sort(list)
    return table.concat(list, ",")
end

local function levelSweep(index)
    local mons = emu:read32(caveInfos()[index + 1] + 4)
    for slot = 0, 11 do log("levels_" .. slot, levelsOf(mons + 4 * slot)) end
    -- What a ranged entry would do: every level in between comes up too.
    emu:write8(RANGE_ENTRY, 3)
    emu:write8(RANGE_ENTRY + 1, 5)
    emu:write16(RANGE_ENTRY + 2, 0)
    log("range_demo", levelsOf(RANGE_ENTRY))
end

-- How many of the 100 possible rolls pick each slot, asked of the ROM itself.
local function measureWeights()
    local counts = {}
    for slot = 0, 11 do counts[slot + 1] = 0 end
    for roll = 0, 99 do
        forced = roll
        local slot = call("ChooseWildMonIndex_Land") & 0xFF
        counts[slot + 1] = counts[slot + 1] + 1
    end
    forced = nil
    log("weights", table.concat(counts, ","))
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

-- From the title screen: Continue, then skip any recap of earlier play.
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

local function warpTo(destination, x, y)
    call("SetWarpDestination", destination % 256, destination // 256, 0xFFFFFFFF, x, y)
    call("DoWarp")
    wait(60)
    waitFor("warp", 1200, function() return map() == destination end)
    wait(120)
    settle()
end

local function save()
    local counter = emu:read32(S.gSaveCounter)
    press(START, 40)
    local found = false
    for _ = 1, 10 do
        if emu:read8(S.sStartMenuOrder + emu:read8(S.sStartMenuCursorPos)) == STARTMENU_SAVE then
            found = true
            break
        end
        press(DOWN, 15)
    end
    check(found, "SAVE not in the Start menu")
    press(A, 60)
    for _ = 1, 120 do
        if emu:read32(S.gSaveCounter) ~= counter and idle() then break end
        press(A, 40)
    end
    check(emu:read32(S.gSaveCounter) ~= counter, "the game did not save")
    wait(120)
    log("saved", 1)
    log("saved_selection", selection())
end

local function giveParty(move)
    call("ZeroPlayerPartyMons")
    call("ScriptGiveMon", MEWTWO, 100)
    call("SetMonMoveSlot", S.gPlayerParty, move, 0)
end

local function partyMon(index)
    local mon = S.gPlayerParty + 100 * index
    return string.format("%d:%d:%08x", call("GetMonData3", mon, MON_DATA_SPECIES, 0) & 0xFFFF,
        call("GetMonData3", mon, MON_DATA_LEVEL, 0) & 0xFF, emu:read32(mon))
end

local function logParty()
    local count = emu:read8(S.gPlayerPartyCount)
    log("party_count", count)
    if count > 1 then log("party_second", partyMon(1)) end
end

---------------------------------------------------------------------------
-- Encounters
---------------------------------------------------------------------------
-- Walk back and forth on a clear stretch of one row until a battle starts, then
-- return the wild Pokemon's species and level.
local function meet(roll, left, right, levelRoll)
    forced, forcedLevel, forcedHeld = roll, levelRoll, roll and 0 or nil
    local before = rolls
    emu:write16(S.gBattleMons + 0x58, 0)
    local key = RIGHT
    local started = false
    for _ = 1, 3000 do
        if inBattle() or not isCb2("CB2_Overworld") then started = true break end
        if idle() then
            local x = pos()
            if x <= left then key = RIGHT elseif x >= right then key = LEFT end
            emu:setKeys(key)
            wait(16)
            emu:setKeys(0)
        end
        wait(2)
    end
    check(started, "no wild encounter")
    waitFor("wild battle", 3000, function()
        return inBattle() and isCb2("BattleMainCB2") and emu:read16(S.gBattleMons + 0x58) ~= 0
    end)
    forced, forcedLevel, forcedHeld = nil, nil, nil
    check(rolls > before, "the battle did not come from a land slot roll")
    -- The opposing battler: species, level and held item.
    local foe = S.gBattleMons + 0x58
    return emu:read16(foe), emu:read8(foe + 0x2A), emu:read16(foe + 0x2E)
end

local function runAway()
    for _ = 1, 200 do
        if isCb2("CB2_Overworld") and not inBattle() then break end
        -- B advances text. Press A only once the cursor really is on RUN.
        press(B); press(DOWN); press(RIGHT)
        if emu:read8(S.gActionSelectionCursor) == 3 then press(A, 30) end
    end
    check(isCb2("CB2_Overworld") and not inBattle(), "could not run")
    wait(120)
    settle()
end

local function catch()
    local threw = false
    for _ = 1, 200 do
        if isCb2("CB2_Overworld") and not inBattle() then break end
        if not threw then
            press(B); press(UP); press(LEFT); press(RIGHT); press(A, 150)
            if inBattle() and not isCb2("BattleMainCB2") then -- the Bag is open
                press(RIGHT, 40); press(RIGHT, 40); press(A, 40); press(A, 120)
                threw = true
            end
        else
            press(B, 20) -- also declines the nickname prompt
        end
    end
    check(threw and isCb2("CB2_Overworld") and not inBattle(), "catch did not finish")
    wait(120)
    settle()
end

local function walk(prefix, slot, left, right, levelRoll)
    local species, level, item = meet(CFG.slotRolls[slot + 1], left, right, levelRoll)
    log(prefix .. slot, species .. ":" .. level .. ":" .. item)
    emu:screenshot(CFG.dir .. "/encounter-" .. prefix .. slot .. ".png")
    runAway()
end

local function everySlot(left, right, levelRoll)
    for slot = 0, 11 do walk("slot_", slot, left, right, levelRoll) end
end

-- For each species, how many areas the Pokedex marks and where.
local function logDexAreas(prefix)
    -- The area screen only marks islands the player has visited.
    call("FlagSet", CFG.sixIslandFlag)
    for _, species in ipairs(CFG.dexSpecies) do
        local count = call("GetSpeciesPokedexAreaMarkers", species, MARKERS)
        local marks = {}
        for i = 0, count - 1 do marks[#marks + 1] = string.format("%04x", emu:read16(MARKERS + 4 * i)) end
        log((prefix or "") .. "dex_" .. species, count .. ":" .. table.concat(marks, ","))
    end
end

---------------------------------------------------------------------------
-- Phases
---------------------------------------------------------------------------
local PHASES = {}
local CAVE_LEFT, CAVE_RIGHT = 8, 14

-- A new game saved in Altering Cave. Nothing writes the selection.
function PHASES.make()
    newGame()
    giveParty(MOVE_PSYCHIC)
    warpTo(M.CAVE, 10, 18)
    log("selection", selection())
    save()
end

-- Select another table with the game's own Mystery Event script.
function PHASES.select()
    continueGame()
    log("selection_before", selection())
    for _ = 1, O.times do
        local old = selection()
        call("ScriptContext_SetupScript", S.MysteryEventScript_AlteringCave)
        for _ = 1, 30 do
            wait(30)
            if idle() and selection() ~= old then break end
            press(A, 40)
        end
        settle()
    end
    log("selection", selection())
    save()
end

-- The cave's encounters, from a save or a new game.
function PHASES.cave()
    if O.new then
        newGame()
        giveParty(MOVE_PSYCHIC)
        warpTo(M.CAVE, 10, 18)
    else
        continueGame()
    end
    check(map() == M.CAVE, "not in Altering Cave")
    log("selection", selection())
    logParty()
    logTables()
    levelSweep(O.active or 0)
    measureWeights()
    everySlot(CAVE_LEFT, CAVE_RIGHT, O.levelRoll or 0)
    logDexAreas()
    if O.catch then
        check(call("AddBagItem", MASTER_BALL, 1) & 0xFF == 1, "no Master Ball")
        local species, level = meet(CFG.slotRolls[O.catch + 1], CAVE_LEFT, CAVE_RIGHT, 0)
        log("caught_wild", species .. ":" .. level)
        catch()
        log("party_count_after", emu:read8(S.gPlayerPartyCount))
        log("caught", partyMon(1))
    end
    log("selection_after", selection())
    if O.save then save() end
end

-- Put each selector value in the save block and walk the listed slots.
function PHASES.selector()
    continueGame()
    check(map() == M.CAVE, "not in Altering Cave")
    for _, value in ipairs(O.values) do
        call("VarSet", VAR_ALTERING_CAVE_WILD_SET, value)
        local prefix = "sel" .. value .. "_"
        log(prefix .. "selection", selection())
        for _, slot in ipairs(O.slots) do walk(prefix .. "slot_", slot, CAVE_LEFT, CAVE_RIGHT, 0) end
        logDexAreas(prefix)
    end
end

-- Walk with no control at all until every species in the list has appeared.
function PHASES.natural()
    continueGame()
    local missing, left = {}, 0
    for _, species in ipairs(O.species) do missing[species], left = true, left + 1 end
    local counts, pairsSeen, total = {}, {}, 0
    while left > 0 and total < O.limit do
        local species, level, item = meet(nil, CAVE_LEFT, CAVE_RIGHT)
        total = total + 1
        counts[species] = (counts[species] or 0) + 1
        pairsSeen[species .. ":" .. level .. ":" .. item] = true
        if missing[species] then missing[species], left = false, left - 1 end
        runAway()
    end
    local list, seen = {}, {}
    for species, n in pairs(counts) do list[#list + 1] = species .. ":" .. n end
    for pair in pairs(pairsSeen) do seen[#seen + 1] = pair end
    log("encounters", total)
    log("missing", left)
    log("counts", table.concat(list, " "))
    log("pairs", table.concat(seen, " "))
end

-- Control: the grass of a nearby map.
function PHASES.nearby()
    continueGame()
    warpTo(M.PATTERN_BUSH, 25, 13)
    measureWeights()
    everySlot(23, 28)
end

-- The cave's door is on a shore that can only be reached by surfing.
function PHASES.gate()
    newGame()
    giveParty(O.surf and MOVE_SURF or MOVE_PSYCHIC)
    if O.surf then call("FlagSet", CFG.badgeFlag) end
    warpTo(M.OUTCAST, 7, 25)
    local function hold(key, frames)
        emu:setKeys(key)
        wait(frames)
        emu:setKeys(0)
        wait(30)
    end
    hold(DOWN, 40)
    log("walk_into_water", at() .. " surfing:" .. tostring(surfing()))
    for _ = 1, 12 do
        if surfing() then break end
        press(A, 60)
    end
    wait(120)
    log("after_a", "surfing:" .. tostring(surfing()))
    if not surfing() then
        for _ = 1, 4 do press(B, 40) end
        return
    end
    settle()
    hold(DOWN, 20)
    log("on_water", at())
    for _ = 1, 8 do
        if map() ~= M.OUTCAST or select(2, pos()) <= 22 then break end
        hold(UP, 12)
    end
    log("back_ashore", at() .. " surfing:" .. tostring(surfing()))
    emu:setKeys(UP)
    waitFor("the cave", 1200, function() return map() == M.CAVE end)
    emu:setKeys(0)
    wait(120)
    settle()
    log("entered", "cave " .. at())
    emu:screenshot(CFG.dir .. "/entered.png")
end

local main = coroutine.create(function()
    wait(1)
    watchRolls()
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
