-- New game with no save file, then Pokedex entries opened with button presses.
-- Only setup (Pokedex flag, seen/caught bits) calls game functions. Records every
-- string the Pokedex screen prints for each entry and saves a picture of it.
local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local TASK_SIZE, NUM_TASKS = 40, 16
local FLAG_SET_SEEN, FLAG_SET_CAUGHT = 2, 3
local MODE_NUMERICAL_NATIONAL = 14
local PAGE = 9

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

local function shot(name)
    emu:screenshot(string.format("%s/%s.png", CFG.dir, name))
end

local function cb2() return emu:read32(S.gMain + 4) end

local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    shot("timeout")
    error(string.format("timed out waiting for %s (callback2=%08x)", what, cb2()))
end

local function call(name, ...)
    local args = {...}
    emu:write32(MAILBOX, S[name] + 1)
    for i = 1, 8 do emu:write32(MAILBOX + 4 * i, args[i] or 0) end
    emu:write32(MAILBOX + 36, emu:read32(S.gMain))
    emu:write32(MAILBOX + 44, 0)
    emu:write32(S.gMain, STUB + 1)
    waitFor(name, 600, function() return emu:read32(MAILBOX + 44) == 1 end)
end

local function findTask(name)
    for i = 0, NUM_TASKS - 1 do
        local task = S.gTasks + TASK_SIZE * i
        if emu:read8(task + 4) == 1 and emu:read32(task) == S[name] + 1 then return task end
    end
end

local function fading() return emu:read8(S.gPaletteFade + 7) >= 0x80 end

local function listItem()
    local task = findTask("ListMenuDummyTask")
    if not task then return nil end
    local menu = task + 8
    local position = emu:read16(menu + 24) + emu:read16(menu + 26)
    return emu:read32(emu:read32(menu) + 8 * position + 4), position
end

local function listReady() return listItem() ~= nil and not fading() end

local printed = {}
local function watch()
    emu:setBreakpoint(function()
        local address, bytes = emu:readRegister("r2"), {}
        for i = 0, 39 do
            local c = emu:read8(address + i)
            if c == 0xFF then break end
            bytes[#bytes + 1] = string.format("%02X", c)
        end
        printed[#printed + 1] = table.concat(bytes)
    end, S.DexScreen_AddTextPrinterParameterized)
end

local function openDex()
    press(START, 40)
    if not findTask("Task_StartMenuHandleInput") then error("start menu did not open") end
    press(A, 10)
    waitFor("Pokedex contents", 900, listReady)
    wait(60)
    for _ = 1, 30 do
        if listItem() == MODE_NUMERICAL_NATIONAL then break end
        press(DOWN, 10)
    end
    if listItem() ~= MODE_NUMERICAL_NATIONAL then error("numerical order not found") end
    press(A, 10)
    waitFor("number list", 900, function() return findTask("Task_DexScreen_NumericalOrder") and listReady() end)
    wait(60)
end

local function moveTo(species)
    for _ = 1, 500 do
        local value, position = listItem()
        if not value then error("number list closed") end
        if value % 0x10000 == species then return end
        local delta = species - 1 - position
        if delta >= PAGE then press(RIGHT, 6)
        elseif delta <= -PAGE then press(LEFT, 6)
        elseif delta > 0 then press(DOWN, 6)
        else press(UP, 6) end
    end
    error("never reached species " .. species)
end

local function visit(entry)
    moveTo(entry.species)
    printed = {}
    press(A, 10)
    waitFor(entry.name .. " entry", 900, function()
        return findTask("Task_DexScreen_ShowMonPage") and not fading()
    end)
    wait(120)
    shot(entry.name)
    log(entry.name, table.concat(printed, ","))
    press(B, 10)
    waitFor(entry.name .. " list", 900, function()
        return findTask("Task_DexScreen_NumericalOrder") and listReady()
    end)
    wait(60)
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    wait(700)
    for i = 1, 1500 do
        if cb2() == S.CB2_Overworld + 1 then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return cb2() == S.CB2_Overworld + 1 end)
    wait(180)
    call("FlagSet", CFG.dexFlag)
    call("EnableNationalPokedex")
    for _, entry in ipairs(CFG.species) do
        call("GetSetPokedexFlag", entry.species, FLAG_SET_SEEN)
        call("GetSetPokedexFlag", entry.species, FLAG_SET_CAUGHT)
    end
    wait(120)
    watch()
    openDex()
    for _, entry in ipairs(CFG.species) do visit(entry) end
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
