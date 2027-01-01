-- PC storage menu window test, autorun inside mGBA 0.11. run.py prepends a CFG
-- table (rom kind, symbols, stub bytes, cycle counts, log and save folder).
-- Only setup (new game, party, warp) calls game functions. Every PC menu is
-- driven with button presses, starting from the PC in Viridian's Pokemon Center.

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local RATTATA, FLAG_SYS_POKEMON_GET = 19, 0x828
local MB_PC, MAP_GROUP, MAP_NUM = 0x83, 5, 4
local WINDOWS_MAX, WINDOW_SIZE, TASK_SIZE, NUM_TASKS = 32, 12, 40, 16
local CONTEXT_SHUTDOWN = 2
local DMA_REQUESTS, DMA_REQUEST_SIZE = 128, 16
local STORAGE_MENU_INPUT = 2 -- STATE_HANDLE_INPUT
local OPTION_EXIT = 4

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

local shots = 0
local function shot(name)
    shots = shots + 1
    emu:screenshot(string.format("%s/%02d-%s.png", CFG.dir, shots, name))
end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    shot("timeout")
    error(string.format("timed out waiting for %s (callback2=%08x)", what, cb2()))
end

local function check(ok, message)
    if not ok then
        shot("failed")
        error(message)
    end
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

---------------------------------------------------------------------------
-- Observed state
---------------------------------------------------------------------------
local function findTask(address)
    for i = 0, NUM_TASKS - 1 do
        local task = S.gTasks + TASK_SIZE * i
        if emu:read8(task + 4) == 1 and emu:read32(task) == address + 1 then return task end
    end
end

local function taskData(task, n) return emu:read16(task + 8 + 2 * n) end

local function topMenu() return findTask(S.Task_MultichoiceMenu_HandleInput) end
local function storageMenu()
    local task = findTask(S.Task_PCMainMenu)
    if task and taskData(task, 0) == STORAGE_MENU_INPUT and isCb2("CB2_Overworld") then return task end
end
local function playerMenu() return findTask(S.Task_PlayerPcTopMenu) end

local function idle()
    return isCb2("CB2_Overworld") and emu:read8(S.sLockFieldControls) == 0
        and emu:read8(S.sGlobalScriptContextStatus) == CONTEXT_SHUTDOWN
        and not findTask(S.Task_PCMainMenu) and not topMenu()
end

-- Allocated window slots, by the background field of gWindows.
local function windows()
    local ids = {}
    for id = 0, WINDOWS_MAX - 1 do
        if emu:read8(S.gWindows + WINDOW_SIZE * id) ~= 0xFF then ids[#ids + 1] = id end
    end
    return table.concat(ids, ","), #ids
end

local function slotFree(id) return emu:read8(S.gWindows + WINDOW_SIZE * id) == 0xFF end

local function heapUsed()
    local block, used, count = S.gHeap, 0, 0
    repeat
        check(emu:read16(block + 2) == 0xA3A3, "heap block header is corrupt")
        if emu:read16(block) ~= 0 then used = used + emu:read32(block + 4) end
        count = count + 1
        check(count < 1000, "heap list does not close")
        block = emu:read32(block + 12)
    until block == S.gHeap
    return used
end

-- Pending DMA3 requests, and the bytes of them that read from [from, from + length).
local function dmaReading(from, length)
    local pending, bytes = 0, 0
    for i = 0, DMA_REQUESTS - 1 do
        local request = S.gDma3Requests + DMA_REQUEST_SIZE * i
        local size = emu:read16(request + 8)
        if size ~= 0 then
            pending = pending + 1
            local src = emu:read32(request)
            local overlap = math.min(src + size, from + length) - math.max(src, from)
            if overlap > 0 then bytes = bytes + overlap end
        end
    end
    return pending, bytes
end

-- Every RemoveWindow call, so a release can be counted and not only inferred.
-- For the watched storage menu window, the DMA queue is read while its tile
-- buffer is still allocated, just before RemoveWindow frees it.
local removed, watched, seen = {}, nil, nil
local dmaChecks = 0
local function watchRemoveWindow()
    emu:setBreakpoint(function()
        local id = emu:readRegister("r0") & 0xFF
        removed[id] = (removed[id] or 0) + 1
        if id == watched then
            local window = S.gWindows + WINDOW_SIZE * id
            local data = emu:read32(window + 8)
            local length = 32 * emu:read8(window + 3) * emu:read8(window + 4)
            local pending, bytes = dmaReading(data, length)
            seen = {data = data, length = length, pending = pending, bytes = bytes}
        end
    end, S.RemoveWindow)
end

---------------------------------------------------------------------------
-- Menu navigation
---------------------------------------------------------------------------
-- Press A through messages until the wanted menu is up.
local function advanceTo(what, predicate)
    for _ = 1, 30 do
        press(A, 90)
        if predicate() then return end
    end
    shot("no-" .. what)
    error("never reached " .. what)
end

local function openPC()
    check(idle(), "not idle in the overworld before opening the PC")
    advanceTo("top-menu", topMenu)
    wait(20)
end

local function openStorage()
    advanceTo("storage-menu", storageMenu) -- cursor starts on Someone's PC
    wait(20)
    return storageMenu()
end

local function moveCursor(task, option)
    for _ = 1, 10 do
        if taskData(task, 1) == option then return end
        press(DOWN)
    end
    error("cursor never reached option " .. option)
end

-- Leave the storage menu; return its window ID, releases and the DMA probe.
local function dismissStorage(how)
    local task = storageMenu()
    check(task, "storage menu is not up")
    local id = taskData(task, 15)
    check(not slotFree(id), "storage menu window is not allocated")
    removed, watched, seen = {}, id, nil
    if how == "b" then
        press(B, 5)
    else
        moveCursor(task, OPTION_EXIT)
        press(A, 5)
    end
    waitFor("PC top menu", 900, topMenu)
    wait(60)
    watched = nil
    return id, removed[id] or 0, seen
end

local function logOff(how)
    check(topMenu(), "PC top menu is not up")
    if how == "b" then
        press(B, 5)
    else
        press(DOWN) press(DOWN) press(A, 5) -- Log off is the third of three
    end
    waitFor("overworld", 900, idle)
    wait(60)
end

-- No pending copy may still read the buffer that RemoveWindow is about to free.
local function checkDma(label, probe)
    check(probe, label .. ": storage window was not inspected before removal")
    check(probe.data ~= 0 and probe.length == 5440, label .. ": unexpected tile buffer")
    -- The message box clear is queued in the same frame, so an empty queue
    -- would mean the probe is not looking at the real one.
    check(probe.pending > 0, label .. ": no DMA request pending at removal")
    check(probe.bytes == 0, label .. ": DMA still reads " .. probe.bytes .. " bytes of the freed buffer")
    dmaChecks = dmaChecks + 1
end

local function describe(probe)
    if not probe then return "not_removed" end
    return string.format("pending:%d,from_buffer:%d", probe.pending, probe.bytes)
end

---------------------------------------------------------------------------
-- Setup
---------------------------------------------------------------------------
local function newGame()
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    call("ScriptGiveMon", RATTATA, 5)
    call("ScriptGiveMon", RATTATA, 5)
end

local function warp(x, y)
    call("SetWarpDestination", MAP_GROUP, MAP_NUM, 0xFFFFFFFF, x, y)
    call("DoWarp")
    wait(240)
    waitFor("warp", 1200, idle)
end

local function goToPC()
    warp(7, 6)
    local px, py
    for y = 0, 12 do
        for x = 0, 20 do
            if not px and call("MapGridGetMetatileBehaviorAt", x + 7, y + 7) == MB_PC then px, py = x, y end
        end
    end
    check(px, "no PC metatile on the map")
    log("pc_tile", px .. "," .. py)
    warp(px, py + 1)
    press(UP, 60) -- face the PC
    local sb1 = emu:read32(S.gSaveBlock1Ptr)
    check(emu:read16(sb1) == px and emu:read16(sb1 + 2) == py + 1, "player is not below the PC")
end

---------------------------------------------------------------------------
-- Scenarios
---------------------------------------------------------------------------
local baseline, baselineCount, baselineHeap

-- One full visit: overworld -> PC -> storage menu -> dismiss -> log off.
local function cycle(label, how, leaks)
    local _, before = windows()
    openPC()
    local atTop, topCount = windows()
    openStorage()
    shot(label .. "-storage")
    local id, releases, probe = dismissStorage(how)
    local back = windows()
    local freed = slotFree(id)
    logOff(how)
    local after, count = windows()
    local heap = heapUsed()
    log(label, string.format("window=%d releases=%d dma=%s top=%s back=%s overworld=%s heap=%d",
        id, releases, describe(probe), atTop, back, after, heap))
    if leaks then
        check(releases == 0 and count == before + 1, label .. ": control did not leak one window")
    else
        check(releases == 1, label .. ": storage window released " .. releases .. " times")
        checkDma(label, probe)
        check(back == atTop, label .. ": windows at the PC menu changed, " .. atTop .. " -> " .. back)
        check(after == baseline, label .. ": overworld windows " .. after .. ", wanted " .. baseline)
        check(heap == baselineHeap, label .. ": overworld heap " .. heap .. ", wanted " .. baselineHeap)
    end
end

-- Into a storage screen and back, then dismiss the rebuilt menu.
local function storageRoundTrip(option, how)
    local label = "box" .. option .. "_" .. how
    openPC()
    local task = openStorage()
    local atMenu = windows()
    moveCursor(task, option)
    press(A, 10)
    waitFor("storage screen", 900, function() return isCb2("CB2_PokeStorage") end)
    wait(300)
    shot(label .. "-screen")
    for _ = 1, 8 do
        if not isCb2("CB2_PokeStorage") then break end
        press(B, 90) -- B asks "continue?"; B again leaves the box
    end
    waitFor("storage menu after the box", 900, storageMenu)
    wait(90)
    task = storageMenu()
    check(taskData(task, 1) == option, label .. ": cursor did not return to the option used")
    local returned = windows()
    local id, releases, probe = dismissStorage(how)
    logOff(how)
    local after = windows()
    local heap = heapUsed()
    log(label, string.format("window=%d releases=%d dma=%s menu=%s returned=%s overworld=%s heap=%d",
        id, releases, describe(probe), atMenu, returned, after, heap))
    check(returned == atMenu, label .. ": windows after the box " .. returned .. ", wanted " .. atMenu)
    check(releases == 1, label .. ": storage window released " .. releases .. " times")
    checkDma(label, probe)
    check(after == baseline and heap == baselineHeap, label .. ": resources not back to baseline")
end

local function playerPcRoundTrip(how)
    local label = "playerpc_" .. how
    openPC()
    local atTop = windows()
    press(DOWN)
    advanceTo("player-pc", playerMenu)
    wait(30)
    shot(label)
    press(B, 5)
    waitFor("PC top menu", 900, topMenu)
    wait(60)
    local back = windows()
    logOff(how)
    local after = windows()
    log(label, string.format("top=%s back=%s overworld=%s", atTop, back, after))
    check(back == atTop, label .. ": windows at the PC menu changed")
    check(after == baseline and heapUsed() == baselineHeap, label .. ": resources not back to baseline")
end

--[[FOLLOWUP]]

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    if CFG.probe then
        undebuggedFailure() -- sets no breakpoint, so mGBA attaches no debugger
        return
    end
    goToPC()
    watchRemoveWindow()
    wait(60)
    baseline, baselineCount = windows()
    baselineHeap = heapUsed()
    log("baseline_windows", baseline)
    log("baseline_heap", baselineHeap)

    local leaks = CFG.kind == "stock"
    for _, how in ipairs({"b", "exit"}) do
        for i = 1, CFG.cycles do cycle(how .. i, how, leaks) end
        log(how .. "_cycles", CFG.cycles)
    end
    local _, count = windows()
    log("extra_windows_after_cycles", count - baselineCount)
    log("extra_heap_after_cycles", heapUsed() - baselineHeap)

    if not leaks then
        for option = 0, 3 do
            storageRoundTrip(option, option % 2 == 0 and "b" or "exit")
        end
        playerPcRoundTrip("b")
        playerPcRoundTrip("exit")
        -- The PC still opens and takes input after all of the above.
        cycle("final_b", "b", false)
        cycle("final_exit", "exit", false)
        log("reopened", 1)
        log("dma_checks", dmaChecks)
    end
    allocationFailure()
    hallOfFame()
    oaksPC()
    shot("end")
end)

local finished = false
log("started", 1)
local frames = 0
callbacks:add("frame", function()
    if finished then return end
    -- Heartbeat: run.py stops a run whose log stops growing.
    frames = frames + 1
    if frames % 300 == 0 then out:write("tick\n"); out:flush() end
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
