-- Storage reopen allocation failure, and where execution goes after the
-- assert's 0xEFFF. alloc_paths.py composes this after pc_window_test.lua's
-- helpers and pc_followup.lua. It only records; alloc_paths.py judges.
--
-- CFG.mode: forced (breakpoints, so a debugger), nop (a patched ROM copy, no
-- breakpoints), trace_return, trace_entry, trace_menu and trace_leak (no
-- breakpoints, single instruction steps).

local DEPOSIT, MOVE = 1, 2
local LARGE_BLOCK = 0x1000
local FULL_STEPS, PATH_STEPS, MAX_EDGES = 96, 2000000, 3000
local stepping = false

-- Registers can read as negative numbers; keep 32 bits so they print as 8 digits.
local function reg(name) return emu:readRegister(name) & 0xFFFFFFFF end
local function inStorage() return isCb2("CB2_PokeStorage") end

-- Mark every free block of LARGE_BLOCK bytes or more as used.
local function markFree()
    local marked, left, block = {}, {}, S.gHeap
    repeat
        check(emu:read16(block + 2) == 0xA3A3, "heap block header is corrupt")
        if emu:read16(block) == 0 then
            if emu:read32(block + 4) >= LARGE_BLOCK then
                emu:write16(block, 1)
                marked[#marked + 1] = block
            else
                left[#left + 1] = emu:read32(block + 4)
            end
        end
        block = emu:read32(block + 12)
    until block == S.gHeap
    log("blocks_marked", #marked)
    log("free_blocks_left", table.concat(left, ","))
    return marked
end

local function unmark(marked)
    for _, block in ipairs(marked) do emu:write16(block, 0) end
    log("restored", 1)
end

local function largestFree()
    local best, block = 0, S.gHeap
    repeat
        check(emu:read16(block + 2) == 0xA3A3, "heap block header is corrupt")
        if emu:read16(block) == 0 then best = math.max(best, emu:read32(block + 4)) end
        block = emu:read32(block + 12)
    until block == S.gHeap
    return best
end

---------------------------------------------------------------------------
-- The Deposit screen's summary round trip
---------------------------------------------------------------------------
-- From the party cursor: the mon's menu, whose second line is SUMMARY.
local function openSummary()
    press(A, 40)
    press(DOWN, 20)
    press(A, 10)
    waitFor("summary screen", 900, function() return isCb2("CB2_RunPokemonSummaryScreen") end)
    wait(180)
end

-- B out of the summary, which returns through CB2_ReturnToPokeStorage.
-- atReturn runs once, on a frame where that callback is set and has not run.
-- Returns how many frames showed it.
local function closeSummary(atReturn, finished)
    local seen = 0
    emu:setKeys(B)
    for frame = 1, 1200 do
        coroutine.yield()
        if frame == 3 then emu:setKeys(0) end
        if isCb2("CB2_ReturnToPokeStorage") then
            seen = seen + 1
            if seen == 1 and atReturn then atReturn() end
        end
        if finished() then return seen end
    end
    emu:setKeys(0)
    shot("timeout")
    error(string.format("the summary screen did not lead back (callback2=%08x)", cb2()))
end

local overworldWindows

local function enterDeposit()
    goToPC()
    overworldWindows = select(2, windows())
    openPC()
    local task = openStorage()
    moveCursor(task, DEPOSIT)
    wait(30)
    log("menu_windows_before", windows())
    log("menu_heap_before", heapUsed())
    log("menu_tasks_before", activeTasks())
    press(A, 10)
    waitFor("storage screen", 900, inStorage)
    wait(300)
end

-- A successful round trip: the positive control for the same route.
local function roundTrip(prefix)
    log(prefix .. "_heap_before", heapUsed())
    openSummary()
    log(prefix .. "_seen", closeSummary(nil, inStorage))
    wait(300)
    log(prefix .. "_heap_after", heapUsed())
    log(prefix .. "_pointer", emu:read32(S.gStorage))
    shot(prefix)
end

-- The state the failed reopen must leave behind: the storage menu.
local function recordReturn()
    local task = storageMenu()
    log("return_screen", task and "storage_menu" or string.format("callback2_%08x", cb2()))
    log("storage_pointer", emu:read32(S.gStorage))
    shot("returned")
    check(task, "storage menu did not come back after the failed allocation")
    log("cursor", taskData(task, 1))
    log("menu_windows_after", windows())
    log("menu_heap_after", heapUsed())
    log("menu_tasks_after", activeTasks())
    log("dma_stale_after", dmaStale())
    local seen = {taskData(task, 1)}
    press(DOWN, 30)
    seen[#seen + 1] = taskData(task, 1)
    press(UP, 30)
    seen[#seen + 1] = taskData(task, 1)
    log("input", table.concat(seen, ">"))
    return task
end

local function retryAndClose(task)
    enterScreen(task, DEPOSIT)
    roundTrip("retry")
    leaveScreen()
    dismissStorage("b")
    logOff("b")
    -- Counted, not watched: these modes set no RemoveWindow breakpoint.
    log("retry_extra_windows", select(2, windows()) - overworldWindows)
    log("retry_dma_stale", dmaStale())
end

local function forced()
    local watch = {armed = false, forced = 0, calls = 0, entered = 0, exits = 0, skipped = 0}
    emu:setBreakpoint(function() watch.entered = watch.entered + 1 end, S.CB2_ReturnToPokeStorage)
    emu:setBreakpoint(function()
        if (reg("lr") & ~1) ~= CFG.returnSite then return end
        watch.calls = watch.calls + 1
        watch.size = reg("r0")
        if watch.armed then
            watch.armed = false
            watch.forced = watch.forced + 1
            watch.expectAssert = true
            emu:writeRegister("r0", 0x1C000 * 2) -- no block can satisfy this
        end
    end, S.Alloc)
    emu:setBreakpoint(function() watch.result = reg("r0") end, CFG.returnSite)
    emu:setBreakpoint(function()
        if not watch.expectAssert then return end
        watch.expectAssert = false
        watch.line = reg("r1")
        watch.stop = reg("r3")
        watch.skipped = watch.skipped + 1
        emu:writeRegister("r3", 0)
        log("alloc_debugger_intervention", "AGBAssert_r3_1_to_0,skipped_illegal_opcode_0xEFFF")
    end, S.AGBAssert)
    emu:setBreakpoint(function()
        watch.exits = watch.exits + 1
        watch.staleAtExit = dmaStale()
    end, S.CB2_ExitPokeStorage)

    local function records(prefix)
        log(prefix .. "_calls", watch.calls)
        log(prefix .. "_size", watch.size)
        log(prefix .. "_result", watch.result)
        log(prefix .. "_entered", watch.entered)
    end

    enterDeposit()
    roundTrip("control")
    records("control")
    openSummary()
    watch.armed = true
    local sawStorage = false
    closeSummary(nil, function()
        if inStorage() then sawStorage = true end
        return watch.exits > 0 and storageMenu()
    end)
    wait(90)
    log("forced", watch.forced)
    records("failed")
    log("assert_line", watch.line)
    log("assert_stop", watch.stop)
    log("assert_stop_skipped", watch.skipped)
    log("exit_calls", watch.exits)
    log("dma_stale_at_exit", watch.staleAtExit)
    log("storage_screen_seen", sawStorage and 1 or 0)
    retryAndClose(recordReturn())
    records("retry")
    log("forced_total", watch.forced)
end

-- The same failure on a ROM copy whose assert executes a no-op, not 0xEFFF.
-- No breakpoint is set; the heap is marked full until the reopen has run.
local function nop()
    enterDeposit()
    roundTrip("control")
    openSummary()
    local marked, restored, exitSeen, storageSeen = nil, false, false, false
    log("forced_seen", closeSummary(function() marked = markFree() end, function()
        if not marked then return false end
        if isCb2("CB2_ReturnToPokeStorage") then return false end
        if not restored then
            unmark(marked)
            restored = true
        end
        if inStorage() then storageSeen = true end
        if isCb2("CB2_ExitPokeStorage") then exitSeen = true end
        return storageMenu()
    end))
    wait(90)
    log("exit_seen", exitSeen and 1 or 0)
    log("storage_screen_seen", storageSeen and 1 or 0)
    retryAndClose(recordReturn())
end

---------------------------------------------------------------------------
-- Single stepping: no breakpoint, so mGBA attaches no debugger
---------------------------------------------------------------------------
local function state()
    return string.format("pc=%08x cpsr=%08x sp=%08x lr=%08x r0=%08x r1=%08x r2=%08x r3=%08x r12=%08x",
        reg("pc"), reg("cpsr"), reg("sp"), reg("lr"), reg("r0"), reg("r1"), reg("r2"), reg("r3"), reg("r12"))
end

local function stackReturns()
    local list = {}
    for address = reg("sp") & ~3, 0x03007F00, 4 do
        local word = emu:read32(address)
        if word >= 0x08000000 and word < 0x0A000000 and word & 1 == 1 then
            list[#list + 1] = string.format("%08x", word)
        end
    end
    return table.concat(list, ",")
end

local function recordBios()
    local ok, err = pcall(function()
        local words = {}
        for offset = 0, 0x1FC, 4 do
            words[#words + 1] = string.format("%08x", emu.memory.bios:read32(offset) & 0xFFFFFFFF)
        end
        log("bios_words", table.concat(words, ","))
    end)
    if not ok then log("bios_unreadable", err) end
    log("header_9c", emu:read8(0x0800009C))
end

-- A frame that ends inside emu:step() runs the frame callback inside this one,
-- and mGBA clears its script context when that inner call returns. Put it back,
-- or the next emu: call fails with "Function called from invalid context".
local function step()
    local registry = debug.getregistry()
    local context = registry.mCtx
    emu:step()
    registry.mCtx = context
end

-- Step from here until the CPU enters undefined mode, then record what it does.
-- keys are held for the first three frames. marked blocks are freed again once
-- the allocator has given up, so a later allocation sees the heap as it was.
local function traceFailure(keys, maxFrames, marked)
    -- The first step into each function, by the pc read after reaching it.
    local names = {"Alloc", "AllocInternal", "AddWindow", "EnterPokeStorage", "CB2_ReturnToPokeStorage",
        "CreatePCMainMenu", "CB2_ExitPokeStorage", "AGBAssert"}
    local entry = {}
    for _, name in ipairs(names) do entry[S[name] + 2] = name end
    local last, seenEntry = {}, {}

    stepping = true
    if keys then emu:setKeys(keys) end
    local start, steps, hit = emu:currentFrame(), 0, false
    local beforePc, beforeLr = 0, 0
    while true do
        local pc = reg("pc")
        local name = entry[pc]
        if name and beforePc ~= pc then
            last[name] = string.format("r0=%08x r1=%08x r3=%08x lr=%08x", reg("r0"), reg("r1"), reg("r3"), reg("lr"))
            seenEntry[name] = (seenEntry[name] or 0) + 1
            if name == "AGBAssert" then log("assert_stack", stackReturns()) end
        end
        if reg("cpsr") & 0x1F == 0x1B then
            hit = true
            break
        end
        beforePc, beforeLr = pc, reg("lr")
        step()
        steps = steps + 1
        if steps % 128 == 0 then
            local frames = emu:currentFrame() - start
            if keys and frames >= 3 then emu:setKeys(0); keys = nil end
            if frames > maxFrames then break end
        end
        if steps % 200000 == 0 then out:write("tick\n"); out:flush() end
    end
    emu:setKeys(0)
    log("steps_to_exception", steps)
    log("undef_hit", hit and 1 or 0)
    for _, name in ipairs(names) do
        if last[name] then log("last_" .. name, last[name]) end
        log("entries_" .. name, seenEntry[name] or 0)
    end
    check(hit, "no undefined instruction exception was reached")
    log("before_pc", string.format("%08x", beforePc))
    log("before_lr", string.format("%08x", beforeLr))
    log("at_exception", state())
    log("callback2_at_exception", string.format("%08x", cb2()))
    recordBios()
    if marked then unmark(marked) end

    for i = 1, FULL_STEPS do
        step()
        log(string.format("step_%03d", i), state())
    end

    -- Every jump, in the order first taken, with how often it was taken.
    local edges, order, previous = {}, {}, reg("pc")
    for i = 1, PATH_STEPS do
        step()
        local pc = reg("pc")
        local delta = pc - previous
        if delta ~= 2 and delta ~= 4 and delta ~= 0 then
            local key = (previous << 32) | pc
            local edge = edges[key]
            if edge then
                edge.count = edge.count + 1
            elseif #order < MAX_EDGES then
                edge = {from = previous, to = pc, first = i, count = 1, lr = reg("lr"), sp = reg("sp")}
                edges[key] = edge
                order[#order + 1] = edge
            end
        end
        previous = pc
        if i % 200000 == 0 then out:write("tick\n"); out:flush() end
    end
    stepping = false
    for i, edge in ipairs(order) do
        log(string.format("edge_%04d", i), string.format("%08x>%08x first=%d count=%d lr=%08x sp=%08x",
            edge.from, edge.to, edge.first, edge.count, edge.lr, edge.sp))
    end
    log("edges", #order)
    log("after_steps", state())

    -- Then run normally and look again.
    wait(600)
    local samples = {}
    for i = 1, 8 do
        samples[i] = string.format("%08x/%08x/%08x", reg("pc"), reg("lr"), reg("cpsr"))
        wait(7)
    end
    log("later_pc_lr_cpsr", table.concat(samples, ","))
    log("later_callback2", string.format("%08x", cb2()))
    local task = findTask(S.Task_PCMainMenu)
    log("later_menu_task", task and string.format("state=%d,window=%d", taskData(task, 0), taskData(task, 15)) or "none")
    shot("later")
    log("trace_complete", 1)
end

local function traceReturn()
    enterDeposit()
    roundTrip("control")
    openSummary()
    local marked
    log("forced_seen", closeSummary(function() marked = markFree() end, function() return marked ~= nil end))
    traceFailure(nil, 30, marked)
end

local function traceEntry()
    goToPC()
    openPC()
    local task = openStorage()
    moveCursor(task, MOVE)
    wait(30)
    enterScreen(task, MOVE)
    log("control_pointer", emu:read32(S.gStorage))
    task = leaveScreen()
    check(taskData(task, 1) == MOVE, "cursor did not return to Move")
    traceFailure(A, 600, markFree())
end

-- Count the A presses from the PC's top menu to the storage menu.
local function pressesToMenu()
    local presses = 0
    repeat
        press(A, 90)
        presses = presses + 1
        check(presses < 30, "storage menu never opened")
    until storageMenu()
    wait(20)
    return presses
end

local function dismissByButtons()
    press(B, 5)
    waitFor("PC top menu", 900, topMenu)
    wait(60)
    logOff("b")
end

local function traceMenu()
    goToPC()
    openPC()
    local presses = pressesToMenu()
    log("control_presses", presses)
    dismissByButtons()
    openPC()
    for _ = 1, presses - 1 do press(A, 90) end
    traceFailure(A, 600, markFree())
end

-- Retail only: 18 dismissals by button input leave too little heap for the
-- menu's window, with nothing written to the game.
local function traceLeak()
    goToPC()
    wait(60)
    local presses
    for i = 1, 18 do
        openPC()
        presses = pressesToMenu()
        dismissByButtons()
        log("dismissed_" .. i, 1)
    end
    log("largest_free", largestFree())
    openPC()
    for _ = 1, presses - 1 do press(A, 90) end
    traceFailure(A, 600, nil)
end

local MODES = {forced = forced, nop = nop, trace_return = traceReturn, trace_entry = traceEntry,
    trace_menu = traceMenu, trace_leak = traceLeak}

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    MODES[CFG.mode]()
end)

local finished = false
log("started", 1)
local frames = 0
callbacks:add("frame", function()
    -- A frame can end inside emu:step(), while the coroutine is running.
    if finished or stepping then return end
    frames = frames + 1
    if frames % 300 == 0 then out:write("tick\n"); out:flush() end
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
