-- Save/reload follow-up for party reorder and evolution move learning, autorun
-- inside mGBA 0.11. run.py prepends a CFG table (case, phase, symbols, stub
-- bytes, log and output folder).
--
-- "play" starts a new game with no save file, sets up the party with the game's
-- own functions, then uses button presses only, and saves from the Start menu.
-- "reload" is a second mGBA process on that save file. It chooses CONTINUE with
-- button presses. It calls no game function and writes no game memory.
--
-- The script records party records as raw bytes. run.py judges them.

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, START, UP, DOWN = 1, 2, 8, 64, 128
local S = CFG.sym

local RATTATA, PIDGEY, CATERPIE, TOGEPI, METAPOD = 19, 16, 10, 175, 11
local RARE_CANDY, FLAG_SYS_POKEMON_GET = 68, 0x828
local TACKLE, STRING_SHOT, HARDEN, GROWL = 33, 81, 106, 45
local MON_SIZE, TASK_SIZE, NUM_TASKS = 100, 40, 16
local ACTION_CHOOSE_MON, ACTION_SWITCH, ACTION_SWITCHING = 0, 8, 9
local SLOT_CANCEL, STARTMENU_SAVE, QL_STATE_PLAYBACK = 7, 4, 2
-- evolution_scene.c task states
local REPLACE_MOVE, HANDLE_YES_NO, SHOW_MOVE_SELECT, CONFIRM_STOP = 22, 4, 5, 11

local out = assert(io.open(CFG.log, "w"))
local function log(key, value)
    out:write(key, "=", tostring(value), "\n")
    out:flush()
end

local function wait(n)
    for _ = 1, n do coroutine.yield() end
end

local function hold(keys, frames)
    emu:setKeys(keys)
    wait(frames)
end

local function press(key, after)
    hold(key, 3)
    emu:setKeys(0)
    wait(after or 20)
end

local shots = 0
local function shot(label)
    shots = shots + 1
    local name = string.format("%s-%02d-%s.png", CFG.phase, shots, label)
    emu:screenshot(CFG.dir .. "/" .. name)
    log("shot_" .. label, name)
end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

local function waitFor(what, limit, predicate)
    for _ = 0, limit do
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

local function pressUntil(key, what, predicate)
    for _ = 1, 80 do
        if predicate() then return end
        press(key, 40)
    end
    shot("timeout")
    error(string.format("never reached %s (callback2=%08x)", what, cb2()))
end

local function findTask(name)
    for i = 0, NUM_TASKS - 1 do
        local task = S.gTasks + TASK_SIZE * i
        if emu:read8(task + 4) == 1 and emu:read32(task) == S[name] + 1 then return task end
    end
end

local function fieldIdle()
    return isCb2("CB2_Overworld") and emu:read8(S.sLockFieldControls) == 0
        and emu:read8(S.gQuestLogState) < QL_STATE_PLAYBACK
        and not findTask("Task_StartMenuHandleInput")
end

-- The raw 100-byte record of every occupied party slot.
local function record(stage)
    local count = emu:read8(S.gPlayerPartyCount)
    log(stage .. "_count", count)
    for slot = 0, count - 1 do
        local bytes = emu:readRange(S.gPlayerParty + MON_SIZE * slot, MON_SIZE)
        log(stage .. "_mon" .. slot, (bytes:gsub(".", function(c) return string.format("%02x", c:byte()) end)))
    end
end

local function call(name, ...)
    assert(CFG.phase == "play", "game calls are for setup only")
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
-- New game, save, continue
---------------------------------------------------------------------------
local function newGame()
    wait(700)
    log("boot_status", emu:read16(S.gSaveFileStatus))
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
end

local function saveGame()
    waitFor("idle field before saving", 900, fieldIdle)
    local counter = emu:read32(S.gSaveCounter)
    log("counter_before_save", counter)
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
    pressUntil(A, "the finished save", function() return emu:read32(S.gSaveCounter) ~= counter and fieldIdle() end)
    wait(180)
    log("saved_counter", emu:read32(S.gSaveCounter))
    record("saved")
    shot("saved")
end

local function continueGame()
    for _, name in ipairs({"CB2_ContinueSavedGame", "CB2_EnterFieldFromQuestLog"}) do
        local seen = false
        emu:setBreakpoint(function()
            if not seen then log("continued_by_" .. name, 1) end
            seen = true
        end, S[name])
    end
    wait(700)
    log("load_status", emu:read16(S.gSaveFileStatus))
    shot("title")
    for _ = 1, 200 do
        if isCb2("CB2_Overworld") then break end
        press(A, 40)
    end
    for _ = 1, 12 do press(B, 60) end -- skip the recap of earlier play
    waitFor("idle field after CONTINUE", 3000, fieldIdle)
    wait(180)
    log("reload_counter", emu:read32(S.gSaveCounter))
    record("reload")
    shot("reloaded")
end

---------------------------------------------------------------------------
-- Party menu
---------------------------------------------------------------------------
local function cursor() return emu:read8(S.gPartyMenu + 9) end
local function destination() return emu:read8(S.gPartyMenu + 10) end
local function action() return emu:read8(S.gPartyMenu + 11) end
local function partyInput()
    return isCb2("CB2_UpdatePartyMenu") and findTask("Task_HandleChooseMonInput")
end
local function chooseIdle() return partyInput() and action() == ACTION_CHOOSE_MON end

local function moveTo(slot, where)
    for _ = 1, 10 do
        if where() == slot then return end
        press(DOWN)
    end
    error("cursor never reached slot " .. slot)
end

local function startSwitch(slot)
    moveTo(slot, cursor)
    press(A, 30)
    check(findTask("Task_HandleSelectionMenuInput"), "action menu did not open")
    press(DOWN) -- SUMMARY, SWITCH, ...
    press(A, 30)
    check(partyInput() and action() == ACTION_SWITCH, "not asking where to move")
end

local function settle()
    waitFor("party menu idle", 900, chooseIdle)
    wait(90)
end

local function swap(n, from, to)
    startSwitch(from)
    moveTo(to, destination)
    press(A, 5)
    check(action() == ACTION_SWITCHING, "slide animation did not start")
    settle()
    log("swap" .. n .. "_slots", from .. "-" .. to)
    record("swap" .. n)
    shot("swap" .. n)
end

-- B at "Move to where?", A on the same Pokemon, or A on CANCEL.
local function cancel(n, how, from)
    startSwitch(from)
    if how == "b" then
        moveTo((from + 1) % 3, destination)
        press(B, 10)
    elseif how == "same" then
        press(A, 10)
    else
        moveTo(SLOT_CANCEL, destination)
        press(A, 10)
    end
    settle()
    log("cancel" .. n .. "_how", how)
    record("cancel" .. n)
end

local function reorder(egg)
    newGame()
    call("ScriptGiveMon", RATTATA, 5)
    call("ScriptGiveMon", PIDGEY, 6)
    if egg then call("ScriptGiveEgg", TOGEPI) else call("ScriptGiveMon", CATERPIE, 7) end
    wait(120)
    record("before")
    press(START, 40)
    check(findTask("Task_StartMenuHandleInput"), "start menu did not open")
    press(A, 10) -- POKeMON is the only entry before BAG without a Pokedex
    waitFor("party menu", 900, chooseIdle)
    wait(90)
    shot("party-before")
    cancel(1, "b", 0)
    cancel(2, "same", 2)
    swap(1, 0, 1)
    cancel(3, "button", 1)
    swap(2, 1, 2)
    cancel(4, "b", 2)
    cancel(5, "same", 0)
    cancel(6, "button", 2)
    press(B, 10)
    waitFor("start menu", 900, function()
        return isCb2("CB2_Overworld") and findTask("Task_StartMenuHandleInput")
    end)
    wait(60)
    press(B, 30)
    waitFor("field", 900, fieldIdle)
    wait(90)
    record("closed")
    saveGame()
end

---------------------------------------------------------------------------
-- Evolution
---------------------------------------------------------------------------
local function evoData(n)
    local task = findTask("Task_EvolutionScene")
    if task then return emu:read16(task + 8 + 2 * n) end
end

local function prompt(which)
    return isCb2("CB2_EvolutionSceneUpdate") and evoData(0) == REPLACE_MOVE
        and evoData(6) == HANDLE_YES_NO
        and evoData(7) == (which == "delete" and SHOW_MOVE_SELECT or CONFIRM_STOP)
end

local function reachPrompt(which, label)
    waitFor(label .. " prompt", 300, function() return prompt(which) end)
    wait(10)
    shot(label)
end

local function moveCursor(label)
    press(DOWN, 12)
    log(label .. "_down", emu:read8(S.gBattleCommunication + 1))
    shot(label .. "-down")
    press(UP, 12)
    log(label .. "_up", emu:read8(S.gBattleCommunication + 1))
    shot(label .. "-up")
end

local function replaceFirstMove()
    waitFor("move selection screen", 300, function() return isCb2("CB2_RunPokemonSummaryScreen") end)
    wait(60)
    shot("select")
    press(DOWN, 30)
    log("select_down", emu:read8(S.sMoveSelectionCursorPos))
    press(UP, 30)
    log("select_up", emu:read8(S.sMoveSelectionCursorPos))
    press(A, 5)
end

local function finish()
    pressUntil(A, "the Bag", function() return isCb2("CB2_BagMenuRun") end)
    wait(120)
    check(findTask("Task_BagMenu_HandleInput"), "the Bag takes no input")
    shot("bag")
    press(B, 10)
    waitFor("start menu after the Bag", 900, function()
        return isCb2("CB2_Overworld") and findTask("Task_StartMenuHandleInput")
    end)
    wait(60)
    press(B, 30)
    waitFor("idle field", 900, fieldIdle)
    wait(60)
    shot("field")
    record("after")
end

local function evolve(how)
    newGame()
    call("ScriptGiveMon", PIDGEY, 6) -- stays in slot 0 as an untouched neighbour
    call("ScriptGiveMon", METAPOD, 9)
    for slot, move in ipairs({TACKLE, STRING_SHOT, HARDEN, GROWL}) do
        call("SetMonMoveSlot", S.gPlayerParty + MON_SIZE, move, slot - 1)
    end
    call("AddBagItem", RARE_CANDY, 1)
    wait(120)
    record("before")

    waitFor("idle field", 600, fieldIdle)
    press(START, 40)
    press(DOWN) -- POKeMON, then BAG
    press(A, 10)
    waitFor("bag", 900, function() return isCb2("CB2_BagMenuRun") and findTask("Task_BagMenu_HandleInput") end)
    wait(60)
    press(A, 40) -- the Rare Candy, the only item
    press(A, 10) -- USE
    waitFor("party menu", 900, partyInput)
    wait(90)
    moveTo(1, cursor)
    press(A, 60) -- on Metapod
    pressUntil(A, "the evolution scene", function() return isCb2("CB2_EvolutionSceneUpdate") end)

    pressUntil(A, "the delete prompt", function() return prompt("delete") end)
    wait(20)
    shot("delete")

    if how == "ab-replace" or how == "ab-decline" then
        press(A + B, 5) -- both newly pressed on the same frame
        reachPrompt("stop", "stop")
        wait(600)
        log("stop_still_waiting", prompt("stop") and 1 or 0)
        shot("stop-late")
        moveCursor("stop")
        if how == "ab-replace" then
            press(DOWN, 12) -- NO
            press(A, 5)
            pressUntil(A, "the delete prompt again", function() return prompt("delete") end)
            wait(20)
            shot("delete-again")
            press(A, 5)
            replaceFirstMove()
        else
            press(A, 5)
        end
    elseif how == "a-replace" then
        press(A, 5)
        replaceFirstMove()
    else -- b-decline
        press(B, 5)
        reachPrompt("stop", "stop")
        press(A, 5)
    end
    finish()
    -- The retail blackout cases are evidence only; their baseline is the valid path.
    if CFG.save then saveGame() end
end

local main = coroutine.create(function()
    wait(1)
    if CFG.phase == "reload" then
        continueGame()
        return
    end
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    local kind, how = CFG.case:match("^(%a+)%-(.+)$")
    if kind == "reorder" then reorder(how == "egg") else evolve(how) end
end)

local finished = false
log("started", 1)
log("phase", CFG.phase)
log("case", CFG.case)
callbacks:add("frame", function()
    if finished then return end
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
