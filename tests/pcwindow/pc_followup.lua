-- Storage allocation failure and the Hall of Fame and Prof. Oak's PC entries.
-- run.py places this between the shared helpers and the main block of
-- pc_window_test.lua. It only records what it sees; run.py judges the values.

local HEAP_SIZE, EWRAM_BUFFER_HOF = 0x1C000, 0x2000
local FLAG_POKEDEX, FLAG_GAME_CLEAR, SAVE_HALL_OF_FAME = 0x829, 0x82C, 3
local OAK_ENTRY, HOF_ENTRY = 2, 3

local function activeTasks()
    local list = {}
    for i = 0, NUM_TASKS - 1 do
        local task = S.gTasks + TASK_SIZE * i
        if emu:read8(task + 4) == 1 then list[#list + 1] = string.format("%08x", emu:read32(task)) end
    end
    table.sort(list)
    return table.concat(list, ",")
end

-- Pending DMA3 requests whose source lies in the heap but not wholly inside one
-- allocated block.
local function dmaStale()
    local blocks, block = {}, S.gHeap
    repeat
        check(emu:read16(block + 2) == 0xA3A3, "heap block header is corrupt")
        if emu:read16(block) ~= 0 then
            blocks[#blocks + 1] = {block + 16, block + 16 + emu:read32(block + 4)}
        end
        block = emu:read32(block + 12)
    until block == S.gHeap
    local stale = 0
    for i = 0, DMA_REQUESTS - 1 do
        local request = S.gDma3Requests + DMA_REQUEST_SIZE * i
        local size = emu:read16(request + 8)
        local src = emu:read32(request)
        if size ~= 0 and src >= S.gHeap and src < S.gHeap + HEAP_SIZE then
            local inside = false
            for _, b in ipairs(blocks) do
                if src >= b[1] and src + size <= b[2] then inside = true end
            end
            if not inside then stale = stale + 1 end
        end
    end
    return stale
end

-- Alloc calls made by EnterPokeStorage, and the value each returned to it.
local alloc = {armed = false, forced = 0, calls = 0, exits = 0, skipped = 0}
local function watchStorageAllocation()
    emu:setBreakpoint(function()
        local lr = emu:readRegister("lr") & ~1
        if lr ~= CFG.allocReturn then return end
        alloc.calls = alloc.calls + 1
        alloc.size = emu:readRegister("r0")
        if alloc.armed then
            alloc.armed = false
            alloc.forced = alloc.forced + 1
            alloc.expectAssert = true
            emu:writeRegister("r0", HEAP_SIZE * 2) -- no block can satisfy this
        end
    end, S.Alloc)
    -- A failed Alloc first asserts with stop=1, which runs the illegal opcode
    -- 0xEFFF. These breakpoints attach mGBA's debugger, which halts there, so
    -- take the non-stopping branch for the forced failure only.
    emu:setBreakpoint(function()
        if not alloc.expectAssert then return end
        alloc.expectAssert = false
        alloc.assertLine = emu:readRegister("r1")
        alloc.assertStop = emu:readRegister("r3")
        alloc.skipped = alloc.skipped + 1
        emu:writeRegister("r3", 0)
        log("alloc_debugger_intervention", "AGBAssert_r3_1_to_0,skipped_illegal_opcode_0xEFFF")
    end, S.AGBAssert)
    emu:setBreakpoint(function()
        alloc.result = emu:readRegister("r0")
    end, CFG.allocReturn)
    emu:setBreakpoint(function()
        alloc.exits = alloc.exits + 1
        alloc.staleAtExit = dmaStale()
    end, S.CB2_ExitPokeStorage)
end

local function enterScreen(task, option)
    moveCursor(task, option)
    press(A, 10)
    waitFor("storage screen", 900, function() return isCb2("CB2_PokeStorage") end)
    wait(300)
end

local function leaveScreen()
    for _ = 1, 8 do
        if not isCb2("CB2_PokeStorage") then break end
        press(B, 90)
    end
    waitFor("storage menu after the box", 900, storageMenu)
    wait(90)
    return storageMenu()
end

local function allocationFailure()
    local option = 2 -- Move Pokemon: not the default, so a kept cursor means something
    goToPC()
    watchStorageAllocation()
    openPC()
    local task = openStorage()
    moveCursor(task, option)
    wait(30)
    log("alloc_windows_before", windows())
    log("alloc_heap_before", heapUsed())
    log("alloc_tasks_before", activeTasks())
    shot("alloc-before")

    local sawStorage = false
    alloc.armed = true
    press(A, 1)
    for _ = 1, 900 do
        if isCb2("CB2_PokeStorage") then sawStorage = true end
        if alloc.exits > 0 and storageMenu() then break end
        coroutine.yield()
    end
    wait(90)
    log("alloc_forced", alloc.forced)
    log("alloc_size", alloc.size)
    log("alloc_assert_line", alloc.assertLine)
    log("alloc_assert_stop", alloc.assertStop)
    log("alloc_assert_stop_skipped", alloc.skipped)
    log("alloc_return", alloc.result)
    log("alloc_exit_calls", alloc.exits)
    log("alloc_storage_screen_seen", sawStorage and 1 or 0)
    log("alloc_storage_pointer", emu:read32(S.gStorage))
    task = storageMenu()
    log("alloc_return_screen", task and "storage_menu" or string.format("callback2_%08x", cb2()))
    shot("alloc-returned")
    check(task, "storage menu did not come back after the failed allocation")
    log("alloc_cursor", taskData(task, 1))
    log("alloc_windows_after", windows())
    log("alloc_heap_after", heapUsed())
    log("alloc_tasks_after", activeTasks())
    log("alloc_dma_stale_at_exit", alloc.staleAtExit)
    log("alloc_dma_stale_after", dmaStale())

    local seen = {taskData(task, 1)}
    press(DOWN, 30)
    seen[#seen + 1] = taskData(task, 1)
    shot("alloc-input")
    press(UP, 30)
    seen[#seen + 1] = taskData(task, 1)
    log("alloc_input", table.concat(seen, ">"))

    -- The fault is cleared: enter, close and reopen in the same session.
    local reopened = 0
    for visit = 1, 2 do
        if visit == 2 then
            openPC()
            task = openStorage()
        end
        enterScreen(task, option)
        log("alloc_retry" .. visit .. "_return", alloc.result)
        log("alloc_retry" .. visit .. "_size", alloc.size)
        shot("alloc-retry" .. visit .. "-screen")
        leaveScreen()
        local id, releases, probe = dismissStorage("b")
        logOff("b")
        log("alloc_retry" .. visit .. "_releases", releases)
        log("alloc_retry" .. visit .. "_dma", describe(probe))
        log("alloc_retry" .. visit .. "_dma_stale", dmaStale())
        reopened = reopened + 1
    end
    log("alloc_forced_total", alloc.forced)
    log("alloc_calls", alloc.calls)
    log("alloc_retry_visits", reopened)
end

-- The same failure with no breakpoints, so no debugger is attached and the ROM
-- runs its own assert. The heap is exhausted by marking the large free blocks
-- as used until the storage screen's allocation has failed.
local function undebuggedFailure()
    local option = 2
    goToPC()
    openPC()
    local task = openStorage()
    moveCursor(task, option)
    wait(30)
    log("nodebug_windows_before", windows())
    log("nodebug_heap_before", heapUsed())
    log("nodebug_tasks_before", activeTasks())

    local marked, block = {}, S.gHeap
    repeat
        check(emu:read16(block + 2) == 0xA3A3, "heap block header is corrupt")
        if emu:read16(block) == 0 and emu:read32(block + 4) >= 0x1000 then
            emu:write16(block, 1)
            marked[#marked + 1] = block
        end
        block = emu:read32(block + 12)
    until block == S.gHeap
    log("nodebug_blocks_marked", #marked)
    local free = {}
    block = S.gHeap
    repeat
        if emu:read16(block) == 0 then free[#free + 1] = emu:read32(block + 4) end
        block = emu:read32(block + 12)
    until block == S.gHeap
    log("nodebug_free_blocks_left", table.concat(free, ","))

    local exitSeen, storageSeen, restored = false, false, false
    emu:setKeys(A)
    for frame = 1, 900 do
        coroutine.yield()
        if frame == 3 then emu:setKeys(0) end
        if isCb2("CB2_PokeStorage") then storageSeen = true end
        if isCb2("CB2_ExitPokeStorage") then exitSeen = true end
        if not restored and not isCb2("CB2_Overworld") then
            for _, b in ipairs(marked) do emu:write16(b, 0) end
            restored = true
        end
        if restored and storageMenu() then break end
    end
    emu:setKeys(0)
    wait(90)
    -- Where the CPU is, and which return addresses are still on the stack. Reads
    -- only; no breakpoint, so still no debugger.
    local samples = {}
    for i = 1, 5 do
        samples[i] = string.format("%08x/%08x", emu:readRegister("pc"), emu:readRegister("lr"))
        wait(7)
    end
    log("nodebug_cpu_pc_lr", table.concat(samples, ","))
    local returns = {}
    for address = emu:readRegister("sp") & ~3, 0x03007FFC, 4 do
        local word = emu:read32(address)
        if word >= 0x08000000 and word < 0x09000000 and word & 1 == 1 then
            returns[#returns + 1] = string.format("%08x", word)
        end
    end
    log("nodebug_stack_returns", table.concat(returns, ","))
    log("nodebug_alloc_return_on_stack", string.format("%08x", CFG.allocReturn | 1))
    for _, buffer in ipairs({0x08FD0000, 0x09FD0000}) do
        local text = {}
        for i = 0, 255 do
            local byte = emu:read8(buffer + i)
            text[#text + 1] = (byte >= 32 and byte < 127) and string.char(byte) or "."
        end
        log(string.format("nodebug_agbprint_%08x", buffer), table.concat(text))
    end
    log("nodebug_exit_seen", exitSeen and 1 or 0)
    log("nodebug_storage_screen_seen", storageSeen and 1 or 0)
    log("nodebug_storage_pointer", emu:read32(S.gStorage))
    task = storageMenu()
    log("nodebug_return_screen", task and "storage_menu" or string.format("callback2_%08x", cb2()))
    shot("nodebug-returned")
    check(task, "storage menu did not come back after the failed allocation")
    log("nodebug_cursor", taskData(task, 1))
    log("nodebug_windows_after", windows())
    log("nodebug_heap_after", heapUsed())
    log("nodebug_tasks_after", activeTasks())
    local seen = {taskData(task, 1)}
    press(DOWN, 30)
    seen[#seen + 1] = taskData(task, 1)
    press(UP, 30)
    seen[#seen + 1] = taskData(task, 1)
    log("nodebug_input", table.concat(seen, ">"))

    enterScreen(task, option)
    shot("nodebug-storage-after")
    log("nodebug_reentered", isCb2("CB2_PokeStorage") and 1 or 0)
    leaveScreen()
    log("nodebug_closed", storageMenu() and 1 or 0)
end

-- Choose an entry of the PC's top menu, whose cursor starts on the first line.
local function chooseEntry(index)
    for _ = 1, index do press(DOWN, 10) end
    press(A, 5)
end

local function storageStillOpens(label)
    openPC()
    local task = openStorage()
    enterScreen(task, 0)
    log(label .. "_storage_entered", 1)
    shot(label .. "-storage-after")
    leaveScreen()
    local _, releases = dismissStorage("b")
    logOff("b")
    log(label .. "_storage_releases", releases)
    log(label .. "_storage_dma_stale", dmaStale())
end

local function writeTeam()
    local base = S.gDecompressionBuffer
    for i = 0, EWRAM_BUFFER_HOF - 4, 4 do emu:write32(base + i, 0) end
    for i = 0, 1 do
        local mon = base + 20 * i
        emu:write32(mon, 0x12345678)
        emu:write32(mon + 4, 1 + i)
        emu:write16(mon + 8, RATTATA | (5 + i) << 9)
        emu:write8(mon + 10, 0xBB + i) -- nickname "A" or "B"
        emu:write8(mon + 11, 0xFF)
    end
end

local function hallOfFame()
    goToPC()
    call("FlagSet", FLAG_POKEDEX)
    call("FlagSet", FLAG_GAME_CLEAR)
    writeTeam()
    log("hof_save_status", call("TrySavingData", SAVE_HALL_OF_FAME) & 0xFF)
    wait(60)
    log("hof_overworld_windows_before", windows())
    log("hof_overworld_heap_before", heapUsed())
    openPC()
    log("hof_windows_before", windows())
    log("hof_heap_before", heapUsed())
    shot("hof-top-menu")
    chooseEntry(HOF_ENTRY)
    waitFor("Hall of Fame display", 1200, function() return findTask(S.Task_HofPC_HandleInput) end)
    wait(90)
    local task = findTask(S.Task_HofPC_HandleInput)
    local data = emu:read32(S.sHofMonPtr)
    log("hof_species", emu:read16(data + 8) & 0x1FF)
    log("hof_mons", taskData(task, 4))
    shot("hof-first")
    local first = taskData(task, 2)
    press(DOWN, 60)
    task = findTask(S.Task_HofPC_HandleInput)
    check(task, "Hall of Fame display stopped taking input")
    log("hof_selection", first .. ">" .. taskData(task, 2))
    shot("hof-second")
    press(B, 5)
    waitFor("PC top menu after Hall of Fame", 1200, function() return isCb2("CB2_Overworld") and topMenu() end)
    wait(90)
    log("hof_return_screen", "top_menu")
    log("hof_pointers_after", emu:read32(S.sHofMonPtr) .. "," .. emu:read32(S.sHofGfxPtr))
    log("hof_windows_after", windows())
    log("hof_heap_after", heapUsed())
    log("hof_dma_stale", dmaStale())
    shot("hof-returned")
    press(B, 5)
    waitFor("overworld", 900, idle)
    wait(60)
    log("hof_overworld_windows_after", windows())
    log("hof_overworld_heap_after", heapUsed())
    storageStillOpens("hof")
end

local shown = {}
local function watchMessages()
    emu:setBreakpoint(function()
        local address = emu:readRegister("r0")
        shown[#shown + 1] = CFG.texts[address] or string.format("%08x", address)
    end, S.ShowFieldMessage)
end

local function oaksPC()
    goToPC()
    call("FlagSet", FLAG_POKEDEX)
    log("oak_overworld_windows_before", windows())
    log("oak_overworld_heap_before", heapUsed())
    openPC()
    log("oak_windows_before", windows())
    log("oak_heap_before", heapUsed())
    watchMessages()
    shown = {}
    shot("oak-top-menu")
    chooseEntry(OAK_ENTRY)
    local captured = 0
    for _ = 1, 40 do
        wait(150)
        while captured < #shown do
            captured = captured + 1
            shot("oak-message-" .. captured)
        end
        if topMenu() then break end
        press(A, 10)
    end
    check(topMenu(), "Prof. Oak's PC did not return to the PC menu")
    wait(60)
    log("oak_messages", table.concat(shown, ","))
    log("oak_return_screen", "top_menu")
    log("oak_windows_after", windows())
    log("oak_heap_after", heapUsed())
    log("oak_dma_stale", dmaStale())
    shot("oak-returned")
    press(B, 5)
    waitFor("overworld", 900, idle)
    wait(60)
    log("oak_overworld_windows_after", windows())
    log("oak_overworld_heap_after", heapUsed())
    storageStillOpens("oak")
end
