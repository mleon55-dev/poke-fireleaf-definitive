-- Driver for the Icefall Cave and Day Care follow-up tests, autorun inside
-- mGBA 0.11. followup_common.py prepends CFG: symbols, code ranges, stub bytes,
-- the operations to run, the Four Island collision grid, log and shot folder.
--
-- The script only performs operations and records what it sees. It judges
-- nothing that Python can judge from the log: "E|" lines are observed state,
-- "B|" lines are functions the game reached, "T|" lines are a change trace.

local MAILBOX, STUB, SCRATCH = 0x0203FE00, 0x0203FF00, 0x0203FEF0
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local KEYS = {U = UP, D = DOWN, L = LEFT, R = RIGHT}
local DELTA = {U = {0, -1}, D = {0, 1}, L = {-1, 0}, R = {1, 0}}
local OPPOSITE = {U = "D", D = "U", L = "R", R = "L"}
local ORDER = {"U", "D", "L", "R"}
local S = CFG.sym

local MAP_OFFSET, TASK_SIZE, NUM_TASKS = 7, 40, 16
local CRACKED, THIN, HOLE = 0x35A, 0x359, 0x35B
local ICE = {{8, 3}, {10, 5}, {15, 5}, {8, 9}, {9, 9}, {16, 9}, {8, 10}, {9, 10}, {8, 14}}
local FOUR_ISLAND, ICEFALL_1F = "3.15", "1.111"
local FLAG_PENDING_DAYCARE_EGG, VAR_TEMP_1 = 0x266, 0x4001
local FLAGS, VARS, TEMPLATES, TEMPLATE_SIZE = 0xEE0, 0x1000, 0x8E0, 0x18
local QUEST_LOG, SCENE_SIZE, STEP_COUNTER = 0x1300, 0x668, 0x309A
local MON_SIZE, QL_PLAYBACK = 100, 2
local STARTMENU_POKEMON, STARTMENU_SAVE = 1, 4

local out = assert(io.open(CFG.log, "w"))
local function raw(line)
    out:write(line, "\n")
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

local function sb1() return emu:read32(S.gSaveBlock1Ptr) end
local function s16(address)
    local v = emu:read16(address)
    return v >= 0x8000 and v - 0x10000 or v
end
local function mapId() return emu:read8(sb1() + 4) .. "." .. emu:read8(sb1() + 5) end

-- The destination tile of the current step (what PlayerGetDestCoords returns).
local function position()
    local obj = S.gObjectEvents + 36 * emu:read8(S.gPlayerAvatar + 5)
    return s16(obj + 0x10) - MAP_OFFSET, s16(obj + 0x12) - MAP_OFFSET
end
local function at()
    local x, y = position()
    return x .. "," .. y
end

local function locked() return emu:read8(S.sLockFieldControls) end
local function qlState() return emu:read8(S.gQuestLogState) end
local function flag(id) return (emu:read8(sb1() + FLAGS + id // 8) >> (id % 8)) & 1 end
local function var(id) return emu:read16(sb1() + VARS + 2 * (id - 0x4000)) end

local function check(ok, message)
    if not ok then
        shot("failed")
        error(message .. " (map " .. mapId() .. " pos " .. at() .. ")")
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
    emu:write32(MAILBOX, S[name] + 1)
    for i = 1, 8 do emu:write32(MAILBOX + 4 * i, args[i] or 0) end
    emu:write32(MAILBOX + 36, emu:read32(S.gMain)) -- callback1 to restore
    emu:write32(MAILBOX + 44, 0)
    emu:write32(S.gMain, STUB + 1)
    waitFor(name, 600, function() return emu:read32(MAILBOX + 44) == 1 end)
    return emu:read32(MAILBOX + 40)
end

local function idle()
    return isCb2("CB2_Overworld") and locked() == 0 and emu:read8(S.gPlayerAvatar + 3) == 0
        and (emu:read8(S.gPaletteFade + 7) & 0x80) == 0 and qlState() < QL_PLAYBACK
end

-- Field control back and the player no longer moving, for half a second.
local function settle(limit)
    local calm, last = 0, nil
    waitFor("player at rest", limit or 3000, function()
        local here = idle() and at()
        calm = (here and here == last) and calm + 1 or 0
        last = here
        return calm >= 30
    end)
end

---------------------------------------------------------------------------
-- Observed state
---------------------------------------------------------------------------
local function tile(x, y)
    local width, map = emu:read32(S.VMap), emu:read32(S.VMap + 8)
    return emu:read16(map + 2 * (x + MAP_OFFSET + width * (y + MAP_OFFSET))) & 0x3FF
end

local function ice()
    if mapId() ~= ICEFALL_1F or not isCb2("CB2_Overworld") then return "-" end
    local letters = {}
    for _, c in ipairs(ICE) do
        local id = tile(c[1], c[2])
        letters[#letters + 1] = id == THIN and "T" or id == CRACKED and "C" or id == HOLE and "H" or "?"
    end
    return table.concat(letters)
end

local function iceFlags()
    local bits = {}
    for i = 1, #ICE do bits[#bits + 1] = flag(i) end
    return table.concat(bits)
end

-- "x,y" of the Day Care Man, checking that the loaded object agrees with its template.
local function man()
    if mapId() ~= FOUR_ISLAND then return "-" end
    local x, y
    for i = 0, 63 do
        local t = sb1() + TEMPLATES + TEMPLATE_SIZE * i
        if emu:read8(t) == 1 then x, y = s16(t + 4), s16(t + 6) break end
    end
    check(x, "no Day Care Man template")
    for i = 0, 15 do
        local o = S.gObjectEvents + 0x24 * i
        if emu:read32(o) & 1 == 1 and emu:read8(o + 8) == 1
            and emu:read8(o + 10) .. "." .. emu:read8(o + 9) == FOUR_ISLAND then
            local ox, oy = s16(o + 0x10) - MAP_OFFSET, s16(o + 0x12) - MAP_OFFSET
            check(ox == x and oy == y, string.format("man object %d,%d but template %d,%d", ox, oy, x, y))
        end
    end
    return x .. "," .. y
end

local function party() return emu:read8(S.gPlayerPartyCount) end
local function hp(slot) return emu:read16(S.gPlayerParty + MON_SIZE * slot + 86) end

local function record(name, extra)
    local fields = {"E", name, "map=" .. mapId(), "pos=" .. at(), "locked=" .. locked(),
                    "field=" .. (isCb2("CB2_Overworld") and 1 or 0)}
    local function add(key, value) fields[#fields + 1] = key .. "=" .. tostring(value) end
    if CFG.area == "ice" then
        add("ice", ice())
        add("flags", iceFlags())
        add("temp1", var(VAR_TEMP_1))
        add("counter", emu:read8(sb1() + STEP_COUNTER))
        add("hp1", hp(1))
    else
        add("man", man())
        add("egg", flag(FLAG_PENDING_DAYCARE_EGG))
    end
    add("party", party())
    for _, what in ipairs(extra or {}) do
        if what == "species" then
            add("species", call("GetMonData3", S.gPlayerParty + MON_SIZE, 65, 0) & 0xFFFF)
        elseif what == "roamer" then
            add("roamer_group", emu:read8(S.sRoamerLocation))
            add("roamer_map", emu:read8(S.sRoamerLocation + 1))
        elseif what == "heal" then
            local h = sb1() + 0x1C
            add("heal", string.format("%d.%d:%d,%d", emu:read8(h), emu:read8(h + 1), s16(h + 4), s16(h + 6)))
        end
    end
    raw(table.concat(fields, "|"))
    shot(name)
end

local traced = nil
local function trace()
    local field = isCb2("CB2_Overworld")
    local state = string.format("field=%d|map=%s|pos=%s|locked=%d|ql=%d", field and 1 or 0,
        mapId(), field and at() or "-", locked(), qlState())
    if CFG.area == "ice" then
        state = state .. string.format("|ice=%s|flags=%s|temp1=%d", ice(), iceFlags(), var(VAR_TEMP_1))
    end
    if state ~= traced then
        traced = state
        raw(string.format("T|%06d|%s", frame, state))
    end
end

---------------------------------------------------------------------------
-- Hooks and encounter control
---------------------------------------------------------------------------
local HOOKS = {
    battle = "DoStandardWildBattle", roamer = "StartRoamerBattle", hatch = "EggHatch",
    poison = "DoPoisonFieldEffect", ql_check = "TryStartQuestLogPlayback",
    ql_begin = "Task_BeginQuestLogPlayback", continue_direct = "CB2_ContinueSavedGame",
    ql_field = "CB2_EnterFieldFromQuestLog", fly = "CB2_OpenFlyMap", teleport = "FieldCallback_Teleport",
}
local enabled, seen = {}, {}

local INVERSE = 0xEEB9EB65 -- of the LCRNG multiplier, mod 2^32
local function answer(state, increment, value)
    emu:write32(state, (((value << 16) - increment) * INVERSE) & 0xFFFFFFFF)
end

local armed, controlled = false, false
local function roll() return armed and 0 or 1599 end -- 1599 is above every chance

local function setHooks()
    for name, symbol in pairs(HOOKS) do
        check(S[symbol], "no symbol for hook " .. name)
        emu:setBreakpoint(function()
            if name == "battle" or name == "roamer" then armed = false end
            if name == "continue_direct" or name == "ql_check" then seen[name] = true end
            if not enabled[name] then return end
            enabled[name] = false -- one line per arming
            if name == "ql_check" then
                local types = {}
                for i = 0, 3 do types[#types + 1] = emu:read8(sb1() + QUEST_LOG + SCENE_SIZE * i) end
                raw("B|ql_check|scenes=" .. table.concat(types, ","))
            else
                raw("B|" .. name)
            end
        end, S[symbol])
    end
    emu:setBreakpoint(function()
        if not controlled then return end
        local lr = emu:readRegister("lr") & ~1
        if lr >= CFG.wild_start and lr < CFG.wild_end then
            answer(S.gRngValue, 24691, roll())
        elseif armed and lr >= CFG.roamer_start and lr < CFG.roamer_end then
            answer(S.gRngValue, 24691, 0)
        end
    end, S.Random)
    emu:setBreakpoint(function()
        if controlled then answer(S.sWildEncounterData, 12345, roll()) end
    end, S.DoWildEncounterRateDiceRoll)
end

---------------------------------------------------------------------------
-- Movement
---------------------------------------------------------------------------
-- Hold a direction until the player heads for another tile; false if blocked.
local function hold(key, limit)
    local start = at()
    emu:setKeys(KEYS[key])
    local moved = false
    for _ = 1, limit or 90 do
        coroutine.yield()
        if at() ~= start then moved = true break end
        if locked() == 1 then break end
    end
    emu:setKeys(0)
    return moved
end

local function step(key, x, y)
    hold(key)
    settle()
    check(at() == x .. "," .. y, "pressed " .. key .. " and expected " .. x .. "," .. y)
end

-- Hold toward (x, y) and leave at once, for a step that starts an event.
local function walkInto(key, x, y, arm)
    check(hold(key) and at() == x .. "," .. y, "never reached " .. x .. "," .. y)
    if arm then armed = true end
end

local function awaitMap(target)
    waitFor("map " .. target, 1800, function() return mapId() == target end)
    wait(60)
    settle()
end

local function objectTiles()
    local blocked = {}
    for i = 0, 15 do
        local o = S.gObjectEvents + 0x24 * i
        local flags = emu:read32(o)
        if flags & 1 == 1 and flags & 0x10000 == 0 then
            blocked[(s16(o + 0x10) - MAP_OFFSET) .. "," .. (s16(o + 0x12) - MAP_OFFSET)] = true
        end
    end
    return blocked
end

-- Shortest path on the Four Island grid around the loaded objects.
local function path(tx, ty)
    check(mapId() == FOUR_ISLAND, "path only on Four Island")
    local blocked = objectTiles()
    local sx, sy = position()
    local queue, from, head = {{sx, sy}}, {[sx .. "," .. sy] = {}}, 1
    while queue[head] do
        local x, y = queue[head][1], queue[head][2]
        head = head + 1
        if x == tx and y == ty then break end
        for _, d in ipairs(ORDER) do
            local nx, ny = x + DELTA[d][1], y + DELTA[d][2]
            local key = nx .. "," .. ny
            if not from[key] and CFG.grid[ny + 1] and CFG.grid[ny + 1]:sub(nx + 1, nx + 1) == "."
                and not blocked[key] then
                from[key] = {x, y, d}
                queue[#queue + 1] = {nx, ny}
            end
        end
    end
    if not from[tx .. "," .. ty] then return nil end
    local steps, x, y = {}, tx, ty
    while x ~= sx or y ~= sy do
        local back = from[x .. "," .. y]
        table.insert(steps, 1, {back[3], x, y})
        x, y = back[1], back[2]
    end
    return steps
end

-- Reachable tiles, found only by pressing directions and seeing what moves.
-- Stops as soon as the player is south of the gate.
local function explore()
    local visited, count, escaped = {}, 0, false
    local function visit()
        local x, y = position()
        visited[x .. "," .. y] = true
        count = count + 1
        check(count < 150, "exploration left the Day Care area")
        if y >= 15 then escaped = true return end
        for _, d in ipairs(ORDER) do
            local key = (x + DELTA[d][1]) .. "," .. (y + DELTA[d][2])
            if not visited[key] then
                local moved = hold(d, 40)
                settle()
                if moved then
                    visit()
                    if escaped then return end
                    step(OPPOSITE[d], x, y)
                end
            end
        end
    end
    visit()
    return escaped, count
end

---------------------------------------------------------------------------
-- Screens
---------------------------------------------------------------------------
local function awaitingAction()
    return emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseAction + 1
end

local function battle(how)
    emu:setKeys(0)
    waitFor("battle screen", 900, function() return isCb2("BattleMainCB2") end)
    for _ = 1, 300 do
        if awaitingAction() then break end
        press(B, 20)
    end
    check(awaitingAction(), "no action menu")
    wait(20)
    if how == "run" then
        press(RIGHT, 10)
        press(DOWN, 10)
        press(A, 40)
    elseif how == "ball" then
        press(RIGHT, 10) -- BAG
        press(A, 90)
        press(RIGHT, 40) -- key items
        press(RIGHT, 40) -- balls
        shot("bag")
        press(A, 40)
        press(A, 60)
    end
    for _ = 1, 600 do
        if isCb2("CB2_Overworld") then break end
        press(how == "win" and A or B, 30)
    end
    waitFor("return to field", 1200, function() return isCb2("CB2_Overworld") end)
    local outcome = emu:read8(S.gBattleOutcome)
    settle()
    raw("E|battle_end|outcome=" .. outcome)
end

-- A script took over: answer it with B until the field is free again.
local function drive()
    waitFor("script", 900, function() return locked() == 1 or not isCb2("CB2_Overworld") end)
    wait(60)
    shot("script")
    local calm = 0
    for i = 1, 400 do
        calm = idle() and calm + 1 or 0
        if calm >= 3 then break end
        if idle() then wait(30) else press(B, 30) end
        if i == 8 then shot("script-later") end
    end
    settle()
end

local function startMenu(entry)
    press(START, 40)
    for _ = 1, 10 do
        if emu:read8(S.sStartMenuOrder + emu:read8(S.sStartMenuCursorPos)) == entry then return end
        press(DOWN, 15)
    end
    check(false, "Start menu entry " .. entry .. " not found")
end

local function save()
    local counter = emu:read32(S.gSaveCounter)
    startMenu(STARTMENU_SAVE)
    press(A, 60)
    for _ = 1, 120 do
        if emu:read32(S.gSaveCounter) ~= counter and idle() then break end
        press(A, 40)
    end
    check(emu:read32(S.gSaveCounter) ~= counter, "save counter did not change")
    settle()
    wait(180)
    raw("E|saved|map=" .. mapId() .. "|pos=" .. at())
end

local function newGame()
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
    settle()
end

-- CONTINUE from the title screen. "skip" presses B through any recap; "watch"
-- presses nothing once the game has decided how to continue.
local function continueGame(mode)
    enabled.ql_check, enabled.ql_begin, enabled.ql_field, enabled.continue_direct = true, true, true, true
    wait(700)
    raw("T|load_status=" .. emu:read16(S.gSaveFileStatus))
    for _ = 1, 300 do
        if seen.ql_check then break end
        press(A, 40)
    end
    check(seen.ql_check, "CONTINUE was never chosen")
    local playing, maps, last = 0, {}, nil
    local calm, still = 0, nil
    for i = 1, 30000 do
        if qlState() >= QL_PLAYBACK then
            playing = playing + 1
            if isCb2("CB2_Overworld") and mapId() ~= last then
                last = mapId()
                maps[#maps + 1] = last
            end
            if playing % 180 == 1 then shot("recap") end
        end
        local here = idle() and at()
        calm = (here and here == still) and calm + 1 or 0
        still = here
        if calm >= 180 then break end
        if mode == "skip" and qlState() >= QL_PLAYBACK and i % 60 < 3 then
            emu:setKeys(B)
        else
            emu:setKeys(0)
        end
        coroutine.yield()
    end
    emu:setKeys(0)
    settle()
    enabled.ql_begin, enabled.ql_field, enabled.continue_direct = false, false, false
    if mode == "watch" then
        raw(string.format("E|playback|played=%d|maps=%s|frames=%d", playing > 0 and 1 or 0,
            table.concat(maps, ">"), playing))
    end
end

---------------------------------------------------------------------------
-- Operations
---------------------------------------------------------------------------
local OPS = {}
OPS.newgame = newGame
OPS.call = function(name, ...) call(name, ...) end
OPS.poke = function(base, offset, size, value)
    local address = base == "sb1" and sb1() or base == "scratch" and SCRATCH or S[base]
    local write = size == 1 and emu.write8 or size == 2 and emu.write16 or emu.write32
    write(emu, address + offset, value)
end
OPS.setmondata = function(slot, field, value)
    emu:write32(SCRATCH, value)
    call("SetMonData", S.gPlayerParty + MON_SIZE * slot, field, SCRATCH)
end
OPS.warp = function(group, num, x, y)
    call("SetWarpDestination", group, num, 0xFFFFFFFF, x, y)
    call("DoWarp")
    wait(120)
    waitFor("warp", 1200, idle)
    wait(30)
    settle()
    check(mapId() == group .. "." .. num and at() == x .. "," .. y, "warp did not arrive")
end
OPS.path = function(steps)
    for _, s in ipairs(steps) do step(s[1], s[2], s[3]) end
end
OPS.walkinto = walkInto
OPS.rest = function() settle() end
OPS.awaitmap = awaitMap
OPS.battle = battle
OPS.drive = drive
OPS.save = save
OPS.continue = continueGame
OPS.ev = function(name, extra) record(name, extra) end
OPS.arm = function() armed = true end
OPS.hook = function(name, on) enabled[name] = on == 1 end
OPS.through = function(key, target)
    emu:setKeys(KEYS[key])
    for _ = 1, 40 do
        coroutine.yield()
        if locked() ~= 0 then break end
    end
    emu:setKeys(0)
    awaitMap(target)
end
OPS.walkto = function(x, y)
    local steps = path(x, y)
    check(steps, "no path to " .. x .. "," .. y)
    OPS.path(steps)
end
OPS.push = function(name, key)
    local moved = hold(key, 40)
    settle()
    record(name, nil)
    raw("E|" .. name .. "_moved|moved=" .. (moved and 1 or 0))
end
OPS.explore = function()
    local escaped, tiles = explore()
    raw("E|explore|escaped=" .. (escaped and 1 or 0) .. "|end=" .. at() .. "|tiles=" .. tiles)
    shot("explore")
end
OPS.fieldmove = function(slot, kind)
    startMenu(STARTMENU_POKEMON)
    press(A, 120)
    for _ = 1, slot do press(DOWN, 20) end
    press(A, 60)
    shot("field-move-menu")
    press(DOWN, 20) -- the field move is below SUMMARY
    press(A, 60)
    if kind == "fly" then
        wait(180)
        shot("fly-map")
        press(A, 60)
    else
        wait(360) -- the question prints before YES/NO can be chosen
        shot("confirm")
        press(A, 60) -- YES, return to the healing spot
    end
    wait(600)
    settle()
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    setHooks()
    for index, op in ipairs(CFG.ops) do
        raw(string.format("T|op%03d|%s|frame=%d", index, op[1], frame))
        OPS[op[1]](table.unpack(op, 2))
        -- Encounter rolls are controlled once setup is over.
        if op[1] == "newgame" or op[1] == "continue" then controlled = true end
    end
    raw("completed=1")
end)

local finished = false
raw("started=1")
callbacks:add("frame", function()
    if finished then return end
    frame = frame + 1
    local ok, err = coroutine.resume(main)
    if ok and controlled and coroutine.status(main) ~= "dead" then ok, err = pcall(trace) end
    if not ok then
        raw("error=" .. tostring(err))
        pcall(shot, "error")
    end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        emu:setKeys(0)
        raw("done=1")
    end
end)
