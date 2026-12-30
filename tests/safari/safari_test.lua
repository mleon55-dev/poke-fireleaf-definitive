-- Kanto Safari Zone bait/rock test, autorun inside mGBA 0.11. run.py prepends a
-- CFG table (log, symbol addresses, stub bytes, cases) before each launch.
--
-- Battles start through the game's own functions; every turn is then driven
-- through the Safari menu with button presses. Breakpoints set gRngValue on
-- entry to each calculation, so every roll is chosen by the case.

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local ROCK, BAIT, ESCAPE, CATCH = 121, 122, 123, 124 -- offsets in struct BattleStruct
local SNORLAX = 143
local S = CFG.sym

local out = assert(io.open(CFG.log, "w"))
local function log(line)
    out:write(line, "\n")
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
local function inBattle() return (emu:read8(S.gMain + 0x439) & 2) ~= 0 end

local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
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

local function safari(offset) return emu:read8(emu:read32(S.gBattleStruct) + offset) end

----------------------------------------------------------------------------
-- Controlled rolls and direct observations
----------------------------------------------------------------------------
local pending = {}  -- seeds for the next calculation of each kind
local seen = {}     -- what the breakpoints observed this turn
local fleeRolls = 0
local bpError

local function hook(name, fn)
    emu:setBreakpoint(function()
        local ok, err = pcall(fn)
        if not ok then bpError = name .. ": " .. tostring(err) end
    end, S[name])
end

local function installHooks()
    -- Opponent's flee check, made while the turn's action is being selected.
    hook("Cmd_if_random_safari_flee", function()
        fleeRolls = fleeRolls + 1
        seen.flee = string.format("%d,%d,%d", safari(ROCK), safari(BAIT), safari(ESCAPE))
        if pending.flee then emu:write32(S.gRngValue, pending.flee) end
    end)
    hook("HandleAction_ThrowBait", function()
        seen.baitHandler = (seen.baitHandler or 0) + 1
        if pending.dur then emu:write32(S.gRngValue, pending.dur) end
    end)
    hook("HandleAction_ThrowRock", function()
        seen.rockHandler = (seen.rockHandler or 0) + 1
        if pending.dur then emu:write32(S.gRngValue, pending.dur) end
    end)
    hook("Cmd_handleballthrow", function()
        seen.ballFactor = safari(CATCH)
        if pending.shake then emu:write32(S.gRngValue, pending.shake) end
    end)
    -- First Sqrt argument of the ball calculation is 16711680 / odds.
    hook("Sqrt", function()
        if seen.ballFactor and not seen.sqrtArg then seen.sqrtArg = emu:readRegister("r0") end
    end)
    -- The reaction line the game prints: watching, angry or eating.
    hook("PrepareStringBattle", function()
        local id = emu:readRegister("r0") & 0xFFFF
        if id >= CFG.watchingString and id <= CFG.watchingString + 2 then
            seen.message = id - CFG.watchingString
        end
    end)
    hook("BtlController_EmitBallThrowAnim", function()
        seen.shakes = emu:readRegister("r1") & 0xFF
    end)
end

----------------------------------------------------------------------------
local function menuReady()
    if not (inBattle() and isCb2("BattleMainCB2")) then return false end
    local fn = emu:read32(S.gBattlerControllerFuncs)
    for _, address in ipairs(CFG.inputHandlers) do
        if fn == address + 1 then return true end
    end
    return false
end

local function battleOver() return isCb2("CB2_Overworld") and not inBattle() end

local function state()
    return string.format("rock=%d bait=%d catch=%d escape=%d balls=%d",
        safari(ROCK), safari(BAIT), safari(CATCH), safari(ESCAPE), emu:read8(S.gNumSafariBalls))
end

local CURSOR = { ball = 0, bait = 1, rock = 2, run = 3 }

local function choose(action)
    local want = CURSOR[action]
    press(UP, 6); press(LEFT, 6)
    if want & 1 ~= 0 then press(RIGHT, 6) end
    if want & 2 ~= 0 then press(DOWN, 6) end
    local got = emu:read8(S.gActionSelectionCursor)
    if got ~= want then error("cursor " .. got .. ", wanted " .. want) end
    press(A, 8)
end

local function runCase(case)
    call("ZeroPlayerPartyMons")
    call("ScriptGiveMon", SNORLAX, 50)
    call("ZeroEnemyPartyMons")
    call("CreateMon", S.gEnemyParty, case.species, 25, 32, 0, 0, 0, 0)
    emu:write8(S.gNumSafariBalls, 30)

    seen, fleeRolls = {}, 0
    pending = { flee = case.steps[1].flee }
    call("StartWildBattle")

    for turn, step in ipairs(case.steps) do
        local tries = 0
        while not (menuReady() and fleeRolls >= turn) do
            if turn > 1 and battleOver() then error("battle ended before turn " .. turn) end
            tries = tries + 1
            if tries > 600 then error("no action menu on turn " .. turn) end
            press(B, 10)
        end
        wait(20)
        if fleeRolls ~= turn then error("flee checks " .. fleeRolls .. " on turn " .. turn) end
        local opponent = emu:read8(S.gChosenActionByBattler + 1)
        log(string.format("%s turn=%d before %s flee_inputs=%s opponent=%d",
            case.name, turn, state(), seen.flee, opponent))

        local nextStep = case.steps[turn + 1]
        pending = { flee = nextStep and nextStep.flee or case.lastFlee, dur = step.dur, shake = step.shake }
        seen = {}
        choose(step.act)

        -- Wait for the next menu or the end of the battle.
        wait(10)
        tries = 0
        while not (battleOver() or (menuReady() and fleeRolls > turn)) do
            tries = tries + 1
            if tries > 900 then error("turn " .. turn .. " did not resolve") end
            press(B, 10)
        end

        local extra = ""
        if step.act == "ball" then
            extra = string.format(" ball_factor=%s sqrt_arg=%s shakes=%s",
                tostring(seen.ballFactor), tostring(seen.sqrtArg), tostring(seen.shakes))
        elseif step.act == "bait" then
            extra = " bait_calls=" .. tostring(seen.baitHandler)
        elseif step.act == "rock" then
            extra = " rock_calls=" .. tostring(seen.rockHandler)
        end
        if bpError then error(bpError) end
        if battleOver() then
            log(string.format("%s turn=%d after act=%s%s ended=%d",
                case.name, turn, step.act, extra, emu:read8(S.gBattleOutcome)))
            if nextStep then error("battle ended on turn " .. turn) end
        else
            log(string.format("%s turn=%d after act=%s%s %s message=%s",
                case.name, turn, step.act, extra, state(), tostring(seen.message)))
            if not nextStep then error("battle still running after the last step") end
        end
    end
    wait(180)
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end

    -- No save file: play through the title screen and opening speech.
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)

    call("EnterSafariMode")
    installHooks()
    for _, case in ipairs(CFG.cases) do
        log(case.name .. " start species=" .. case.species)
        runCase(case)
        log(case.name .. " end")
    end
end)

local finished = false
log("started")
callbacks:add("frame", function()
    if finished then return end
    local ok, err = coroutine.resume(main)
    if not ok then log("error " .. tostring(err)) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done")
    end
end)
