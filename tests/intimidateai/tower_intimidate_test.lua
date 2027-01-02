-- The trainer AI's read of the player's Ability after a Trainer Tower foe's
-- Intimidate, autorun inside mGBA 0.11. tower.py prepends a CFG table (one
-- session of one ROM). The walking and winning code follows
-- tests/aiformats/ai_formats_test.lua.
--
-- Entry: a new game with no save file; the player's party comes from debugger
-- calls. The player is warped to the Tower lobby, then walks, answers the
-- receptionist and climbs with button input. The game's own scripts start each
-- battle. Floors below the targeted one are won by button input with three
-- fixtures: before each of the player's choices the opposing active Pokemon's HP
-- is set to 1 and the player's Speed to 999, and HealPlayerParty is called before
-- each floor's trigger.
--
-- Targeted floor. Every row loads one savestate:
--   replacement (singles): taken at the first action menu with the foe lead's HP
--     set to 1 and the player's Speed raised (put back before the decision that
--     is read). The player knocks it out; the Tower's Intimidate Pokemon comes
--     in and activates in the game's own code; the row reads its first decision.
--   lead (doubles): taken as the player's Pokemon are sent out, before any
--     switch-in Ability; the row reads the first decision of both AI Pokemon.
-- A row may write the AI's moves, or the player's species, Ability and types, as
-- BattleAI_SetupAIData is entered, after the switch-in Abilities have run.
--
-- Controlled RNG, written to gRngValue as Random() is entered, unless the row is
-- "unforced":
--   BattleAI_SetupAIData          the doubles target flank (row.target)
--   Cmd_get_ability               the species guess for a two-Ability target
--   Cmd_if_random_less_than       255, so no "less than" branch is taken
--   BattleAI_ChooseMoveOrAction   0, so a tie takes the lowest move slot
--
-- Records, one per line:
--   route|what|...                 entry evidence
--   row|name
--   flags|battler|gBattleTypeFlags|aiFlags|trainer
--   read|battler|move|read battler|Ability the AI got|player-side record
--   decide|battler|score0|score1|score2|score3|target|player-side record|foe-side record
--   mon|battler|species|ability|attack stage
--   moves|battler|move0|move1|move2|move3
--   chosen|battler|move
--   msg|text

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local FLAG_SYS_POKEMON_GET = 0x828
local BATTLE_MON_SIZE = 0x58
local SPEED, MOVES, ATTACK_STAGE, ABILITY, TYPE1, TYPE2, HP = 0x06, 0x0C, 0x19, 0x20, 0x21, 0x22, 0x28
local FIRST = 999 -- a Speed fixture, so that the player moves first
local AI_STRUCT, AI_HISTORY = 0x14, 0x18 -- pointers in struct BattleResources
local HISTORY_ABILITIES = 0x20           -- in struct BattleHistory
local TOWER_CHALLENGE_ID, TOWER_RECORDS, TOWER_RECORD_SIZE, FLOORS_CLEARED = 0x3D34, 0x3D38, 12, 8
local SAVE_LAYOUT, UP_STAIRS = 0x32, {15, 6}
local SETUP_SEED = 0x5EED0001

local out = assert(io.open(CFG.log, "w"))
local function log(...)
    local fields = {...}
    for i, v in ipairs(fields) do fields[i] = tostring(v) end
    out:write(table.concat(fields, "|"), "\n")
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

local battlers = CFG.doubles and 4 or 2
local aiBattlers = CFG.doubles and {1, 3} or {1}
local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end
local function resource(offset) return emu:read32(emu:read32(S.gBattleResources) + offset) end

local function list(count, read)
    local values = {}
    for i = 0, count - 1 do values[#values + 1] = read(i) end
    return table.concat(values, ",")
end

---------------------------------------------------------------------------
-- Battle messages
---------------------------------------------------------------------------
local PUNCTUATION = {[0x00] = " ", [0xAB] = "!", [0xAC] = "?", [0xAD] = ".", [0xAE] = "-",
                     [0xB4] = "'", [0xB8] = ",", [0x1B] = "e", [0xFE] = " ", [0xFA] = " ", [0xFB] = " "}

local function message()
    local text = {}
    for i = 0, 119 do
        local c = emu:read8(S.gDisplayedStringBattle + i)
        if c == 0xFF then break end
        if c >= 0xBB and c <= 0xD4 then text[#text + 1] = string.char(65 + c - 0xBB)
        elseif c >= 0xD5 and c <= 0xEE then text[#text + 1] = string.char(97 + c - 0xD5)
        elseif c >= 0xA1 and c <= 0xAA then text[#text + 1] = string.char(48 + c - 0xA1)
        else text[#text + 1] = PUNCTUATION[c] or "" end
    end
    return table.concat(text)
end

local messagesOn, lastMessage = false, ""
local function watchMessages()
    if not messagesOn or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", text)
    end
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local row, applied, decided, pendingRead = nil, false, {}, nil
local route = {menus = 0, battles = 0, outcomes = 0}
local leadSpeed -- the player's real Speed, put back before the replacement's decision

-- A replacement row ignores everything until its Pokemon is on the field.
local function live() return row and (not row.foe or emu:read16(mon(1, 0)) == row.foe) end

local function applyRow()
    for battler, state in pairs(row.mons or {}) do
        if state.species then emu:write16(mon(battler, 0), state.species) end
        if state.ability then emu:write8(mon(battler, ABILITY), state.ability) end
        if state.types then
            emu:write8(mon(battler, TYPE1), state.types[1])
            emu:write8(mon(battler, TYPE2), state.types[2])
        end
        if state.moves then
            for slot = 1, 4 do emu:write16(mon(battler, MOVES + 2 * (slot - 1)), state.moves[slot] or 0) end
        end
    end
end

local function within(address, range) return address >= range[1] and address < range[2] end

-- Make the next Random() return value: the inverse of ISO_RANDOMIZE1.
local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

-- The command after get_ability sees what it returned.
local function finishRead()
    if not pendingRead then return end
    local ai, history = resource(AI_STRUCT), resource(AI_HISTORY)
    log("read", emu:read8(S.gBattlerAttacker), emu:read16(ai + 2), pendingRead, emu:read32(ai + 8),
        emu:read8(history + HISTORY_ABILITIES))
    pendingRead = nil
end

local function setBreakpoints()
    emu:setBreakpoint(function()
        if not live() or applied then return end
        if leadSpeed then emu:write16(mon(0, SPEED), leadSpeed) end
        log("route", "playerspeed", emu:read16(mon(0, SPEED)))
        applyRow()
        applied = true
    end, S.BattleAI_SetupAIData)

    emu:setBreakpoint(function()
        if not live() then return end
        pendingRead = emu:read8(emu:read32(S.sAIScriptPtr) + 1) == 1
            and emu:read8(S.gBattlerAttacker) or emu:read8(S.gBattlerTarget)
    end, S.Cmd_get_ability)
    emu:setBreakpoint(finishRead, S.Cmd_if_equal)
    emu:setBreakpoint(finishRead, S.Cmd_if_not_equal)
    emu:setBreakpoint(finishRead, S.Cmd_if_in_bytes)

    emu:setBreakpoint(function()
        if not live() then return end
        log("flags", emu:read8(S.gActiveBattler), emu:read32(S.gBattleTypeFlags),
            emu:read32(resource(AI_STRUCT) + 0xC), emu:read16(S.gTrainerBattleOpponent_A))
    end, S.BattleAI_ChooseMoveOrAction)

    emu:setBreakpoint(function()
        if not live() then return end
        local caller = emu:readRegister("lr") & ~1
        local sites = CFG.sites
        if within(caller, sites.BattleAI_ChooseMoveOrAction) then
            if not row.unforced then force(0) end
            local ai, history = resource(AI_STRUCT), resource(AI_HISTORY)
            local battler = emu:read8(S.gActiveBattler)
            log("decide", battler, emu:read8(ai + 4), emu:read8(ai + 5), emu:read8(ai + 6), emu:read8(ai + 7),
                emu:read8(S.gBattlerTarget),
                emu:read8(history + HISTORY_ABILITIES), emu:read8(history + HISTORY_ABILITIES + 1))
            for i = 0, battlers - 1 do
                log("mon", i, emu:read16(mon(i, 0)), emu:read8(mon(i, ABILITY)), emu:read8(mon(i, ATTACK_STAGE)))
            end
            log("moves", battler, list(4, function(i) return emu:read16(mon(battler, MOVES + 2 * i)) end))
            decided[battler] = true
        elseif row.unforced then
            return
        elseif within(caller, sites.BattleAI_SetupAIData) then
            force(row.target or 0)
        elseif within(caller, sites.Cmd_get_ability) then
            force(1)
        elseif within(caller, sites.Cmd_if_random_less_than) then
            force(255)
        end
    end, S.Random)

    -- Entry evidence.
    emu:setBreakpoint(function()
        route.menus = route.menus + 1
        log("route", "menu", emu:readRegister("r2"))
    end, S.ScriptMenu_Multichoice)
    emu:setBreakpoint(function()
        route.challenge = true
        log("route", "challenge", emu:read16(S.gSpecialVar_0x8005))
    end, S.StartTrainerTowerChallenge)
    emu:setBreakpoint(function()
        route.battles = route.battles + 1
        log("route", "dobattle")
    end, S.DoTrainerTowerBattle)
    emu:setBreakpoint(function()
        route.outcomes = route.outcomes + 1
        log("route", "outcome", emu:read8(S.gBattleOutcome), emu:read32(S.gBattleTypeFlags))
    end, S.CB2_EndTrainerTowerBattle)
end

---------------------------------------------------------------------------
-- Setup and walking
---------------------------------------------------------------------------
local function fail(what)
    emu:screenshot(CFG.dir .. "/failure.png")
    error(string.format("%s (callback2=%08x, message=%s)", what, cb2(), lastMessage))
end

local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    fail("timed out waiting for " .. what)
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

local function newGame()
    -- With no save file, play through the title screen and opening speech.
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        if i % 50 == 0 then log("phase", "new game", i) end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
end

local function givePlayer()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    for slot, member in ipairs(CFG.players) do
        call("ScriptGiveMon", member.species, member.level, 0)
        for i = 1, 4 do
            call("SetMonMoveSlot", S.gPlayerParty + (slot - 1) * 100, member.moves[i] or 0, i - 1)
        end
    end
end

local function save() return emu:read32(S.gSaveBlock1Ptr) end
local function position()
    local at = save()
    return emu:read16(at), emu:read16(at + 2)
end
local function onMap(map)
    local at = save()
    return emu:read8(at + 4) == map[1] and emu:read8(at + 5) == map[2]
end

local STEPS = {{key = UP, 0, -1}, {key = DOWN, 0, 1}, {key = LEFT, -1, 0}, {key = RIGHT, 1, 0}}

-- First step of a shortest path; grid rows are strings of "." (free) and "#".
local function nextStep(grid, x, y, gx, gy)
    local seen, queue, head = {[y * 1000 + x] = true}, {{x, y}}, 1
    while queue[head] do
        local cx, cy, first = table.unpack(queue[head])
        head = head + 1
        for _, step in ipairs(STEPS) do
            local nx, ny = cx + step[1], cy + step[2]
            local line = grid[ny + 1]
            if line and nx >= 0 and nx < #line and not seen[ny * 1000 + nx]
                    and ((nx == gx and ny == gy) or line:sub(nx + 1, nx + 1) == ".") then
                seen[ny * 1000 + nx] = true
                if nx == gx and ny == gy then return first or step end
                queue[#queue + 1] = {nx, ny, first or step}
            end
        end
    end
end

-- push: the key that takes a directional stair warp once standing on it.
local function walk(what, grid, gx, gy, arrived, push)
    local refused = {}
    for _ = 1, 80 do
        local x, y = position()
        if arrived() then return end
        if push and x == gx and y == gy then
            emu:setKeys(push)
            for _ = 1, 180 do
                coroutine.yield()
                if arrived() then break end
            end
            emu:setKeys(0)
            if arrived() then return end
            fail("the warp at " .. what .. " did not take")
        end
        local step = nextStep(grid, x, y, gx, gy)
        if not step then fail(string.format("no path to %s from %d,%d", what, x, y)) end
        emu:setKeys(step.key)
        for _ = 1, 60 do
            coroutine.yield()
            local nx, ny = position()
            if nx ~= x or ny ~= y or arrived() then break end
        end
        emu:setKeys(0)
        wait(30)
        -- Trainers stand where their scripts left them. A tile that refuses two
        -- steps is one of them; go round it.
        local nx, ny = position()
        if nx == x and ny == y and not arrived() then
            local bx, by = x + step[1], y + step[2]
            refused[by * 1000 + bx] = (refused[by * 1000 + bx] or 0) + 1
            if refused[by * 1000 + bx] == 2 and grid[by + 1] and not (bx == gx and by == gy) then
                grid = {table.unpack(grid)}
                grid[by + 1] = grid[by + 1]:sub(1, bx) .. "#" .. grid[by + 1]:sub(bx + 2)
            end
        end
    end
    fail("did not reach " .. what)
end

local function pressUntil(what, predicate)
    for _ = 1, 200 do
        for _ = 1, 40 do
            if predicate() then return end
            coroutine.yield()
        end
        press(A, 1)
    end
    fail("timed out pressing A for " .. what)
end

local function enterLobbyAndClimb()
    local lobby, floor = CFG.lobby, CFG.plan[1]
    call("SetWarpDestination", lobby.map[1], lobby.map[2], 0xFFFFFFFF, lobby.start[1], lobby.start[2])
    call("DoWarp")
    waitFor("tower lobby", 900, function() return onMap(lobby.map) and isCb2("CB2_Overworld") end)
    wait(150)
    walk("the receptionist's trigger", lobby.grid, lobby.trigger[1], lobby.trigger[2], function()
        local x, y = position()
        return x == lobby.trigger[1] and y == lobby.trigger[2]
    end)
    pressUntil("the challenge question", function() return route.menus >= 1 end)
    wait(60)
    press(A, 1) -- yes
    waitFor("the mode menu", 600, function() return route.menus >= 2 end)
    wait(60)
    for _ = 1, CFG.challenge do press(DOWN, 20) end
    press(A, 30)
    pressUntil("the challenge to start", function() return route.challenge end)
    wait(120)
    -- MB_UP_RIGHT_STAIR_WARP: stepping onto it does nothing by itself.
    walk("the stairs", lobby.grid, lobby.stairs[1], lobby.stairs[2], function() return onMap(floor.map) end, RIGHT)
    waitFor("1F", 900, function() return onMap(floor.map) and isCb2("CB2_Overworld") end)
    wait(180)
end

local function toTrigger(floor)
    local fx, fy = position()
    log("route", "floor", emu:read8(save() + 4), emu:read8(save() + 5), fx, fy)
    call("HealPlayerParty") -- fixture: the Tower does not heal between floors
    log("route", "healed", emu:read8(save() + 5))
    walk("the battle trigger", floor.grid, floor.trigger[1], floor.trigger[2], function()
        local x, y = position()
        return x == floor.trigger[1] and y == floor.trigger[2]
    end)
    local x, y = position()
    log("route", "trigger", x, y)
end

---------------------------------------------------------------------------
-- Battle actions
---------------------------------------------------------------------------
local function controller(battler, name)
    return emu:read32(S.gBattlerControllerFuncs + 4 * battler) == S[name] + 1
end

local function atActionMenu() return isCb2("BattleMainCB2") and controller(0, "HandleInputChooseAction") end

-- B advances any message that waits for a button, answers "no" to changing
-- Pokemon and does nothing on the first action menu.
local function advanceUntil(what, predicate)
    for _ = 1, 100 do
        for _ = 1, 90 do
            if predicate() then return end
            coroutine.yield()
        end
        press(B, 1)
    end
    fail("timed out waiting for " .. what)
end

local function chooseFirstMove()
    advanceUntil("action menu", atActionMenu)
    wait(30)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(0, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    press(A, 10)
end

local function floorsCleared()
    local challenge = emu:read32(save() + TOWER_CHALLENGE_ID)
    return emu:read8(save() + TOWER_RECORDS + TOWER_RECORD_SIZE * challenge + FLOORS_CLEARED)
end

local function logRoster(number)
    local opponent = emu:read32(S.sTrainerTowerOpponent)
    local party = {}
    for i = 0, 599 do party[#party + 1] = string.format("%02x", emu:read8(S.gEnemyParty + i)) end
    log("route", "roster", number, 1, emu:read32(save() + TOWER_CHALLENGE_ID), floorsCleared(),
        emu:read32(S.gBattleTypeFlags), emu:read16(save() + SAVE_LAYOUT),
        list(11, function(i) return emu:read8(opponent + i) end),
        list(2, function(i) return emu:read8(opponent + 0x3C + i) end), table.concat(party))
end

-- Win with button input. The only writes are the fixtures: the opposing active
-- Pokemon's HP is set to 1 and the player's Speed raised before each choice.
local function fight()
    local wanted, away = route.outcomes + 1, 0
    for i = 1, 3000 do
        if i % 100 == 0 then
            log("phase", "fight", i)
            emu:screenshot(CFG.dir .. "/fight.png")
        end
        if route.outcomes >= wanted then return end
        if isCb2("BattleMainCB2") then
            away = 0
            local choosing
            for player = 0, battlers - 1, 2 do
                if controller(player, "HandleInputChooseAction") then
                    for foe = 1, battlers - 1, 2 do
                        if emu:read16(mon(foe, HP)) > 1 then emu:write16(mon(foe, HP), 1) end
                    end
                    for ally = 0, battlers - 1, 2 do emu:write16(mon(ally, SPEED), FIRST) end
                    choosing = "action"
                elseif controller(player, "HandleInputChooseMove") then choosing = "move"
                elseif controller(player, "HandleInputChooseTarget") then choosing = "target"
                end
                if choosing then break end
            end
            if choosing == "action" then
                wait(20) press(LEFT) press(UP) press(A)
            elseif choosing == "move" then
                press(LEFT) press(UP) press(A)
            elseif choosing == "target" then
                press(A)
            else
                press(B, 20) -- messages, and "no" to changing Pokemon
            end
        else
            away = away + 1
            local fainted = emu:read16(mon(0, HP)) == 0 or (battlers == 4 and emu:read16(mon(2, HP)) == 0)
            if away > 6 and fainted then -- the party menu after a player Pokemon fainted
                press(DOWN)
                if battlers == 4 then press(DOWN) end -- the first two are on the field
                press(A, 30) press(A, 60)
            else
                wait(20)
            end
        end
    end
    fail("the battle did not end")
end

---------------------------------------------------------------------------
-- The targeted floor
---------------------------------------------------------------------------
local function newRow(spec)
    row, applied, decided, pendingRead = spec, false, {}, nil
    lastMessage = ""
    log("row", spec.name)
end

local function finishRow()
    wait(40) -- the choice reaches gChosenMoveByBattler on a later frame
    for _, battler in ipairs(aiBattlers) do
        log("chosen", battler, emu:read16(S.gChosenMoveByBattler + 2 * battler))
    end
    emu:screenshot(CFG.dir .. "/" .. row.name .. ".png")
    row = nil
end

local function allDecided()
    for _, battler in ipairs(aiBattlers) do
        if not decided[battler] then return false end
    end
    return true
end

local function capture()
    local state = emu:saveStateBuffer()
    assert(state and #state > 0, "no savestate")
    log("route", "savestate", emu:read32(S.gBattleTypeFlags))
    return state
end

local function leadRows()
    local state = capture()
    for _, spec in ipairs(CFG.rows) do
        assert(emu:loadStateBuffer(state), "savestate did not load")
        newRow(spec)
        advanceUntil("AI decision", allDecided)
        finishRow()
    end
end

local function replacementRows()
    advanceUntil("action menu", atActionMenu)
    wait(120) -- the lead's own decision is over
    local lead = emu:read16(mon(1, 0))
    log("route", "lead", lead, emu:read8(mon(0, ATTACK_STAGE)))
    emu:write16(mon(1, HP), 1)
    leadSpeed = emu:read16(mon(0, SPEED))
    emu:write16(mon(0, SPEED), FIRST)
    local state = capture()
    for _, spec in ipairs(CFG.rows) do
        assert(emu:loadStateBuffer(state), "savestate did not load")
        newRow(spec)
        -- A flinch can stop the knockout, so try again while the lead stands.
        local turns = 0
        while not allDecided() do
            turns = turns + 1
            assert(turns <= 6, "the foe's lead was not knocked out")
            if emu:read16(mon(1, 0)) == lead then emu:write16(mon(1, HP), 1) end
            chooseFirstMove()
            advanceUntil("the replacement's decision", function()
                return allDecided() or (atActionMenu() and emu:read16(mon(1, 0)) == lead)
            end)
        end
        log("route", "turns", turns)
        finishRow()
    end
end

---------------------------------------------------------------------------
-- Session
---------------------------------------------------------------------------
local function play()
    givePlayer()
    enterLobbyAndClimb()
    for number, floor in ipairs(CFG.plan) do
        if number > 1 then
            walk("the up stairs", CFG.plan[number - 1].after, UP_STAIRS[1], UP_STAIRS[2],
                 function() return onMap(floor.map) end, LEFT)
            waitFor("the next floor", 900, function() return onMap(floor.map) and isCb2("CB2_Overworld") end)
            wait(180)
        end
        toTrigger(floor)
        local started = route.outcomes + 1
        pressUntil("the battle", function() return route.battles >= started and isCb2("BattleMainCB2") end)
        messagesOn = number == #CFG.plan
        advanceUntil("send out", function() lastMessage = message() return lastMessage:find("^Go!") ~= nil end)
        logRoster(number)
        if number == #CFG.plan then
            if CFG.replacement then replacementRows() else leadRows() end
            return
        end
        fight()
        waitFor("the floor script to end", 1800, function()
            return isCb2("CB2_Overworld") and emu:read8(S.sLockFieldControls) == 0
        end)
        wait(60)
        log("route", "cleared", floorsCleared())
    end
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    play()
end)

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    watchMessages()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
