-- AI scoring in doubles and special trainer formats, autorun inside mGBA 0.11.
-- run.py prepends a CFG table (one session of one ROM).
--
-- Entry "tower": a new game, then the real Trainer Tower route. The player is
-- warped to the lobby, steps onto the receptionist's trigger, picks the mode from
-- her menu, walks up the stairs to 1F and onto the floor's battle trigger. The
-- game's own script starts the battle and sets its flags.
-- Entry "trainer": a new game and StartTrainerBattle against Youngster Ben or the
-- Twins, whose table entry is patched (party in EWRAM, AI flags, no items).
-- CFG.plan (floors.py) walks several Trainer Tower floors the same way: at each
-- trainer it records the native roster, plays the listed rows from a savestate,
-- records one decision with nothing written or forced (row "native"), and then
-- wins with button input. Winning is a labelled fixture: before each of the
-- player's choices the opposing active Pokemon's HP is written to 1.
-- CFG.orFlags adds a battle type flag as BattleAI_SetupAIData is entered: a
-- fixture for a route that does not exist, not an actual mode entry.
--
-- Row sessions take one savestate as the player's Pokemon is sent out, before the
-- AI has decided anything, and load it for each row. The row's state is written
-- as BattleAI_SetupAIData is entered. "turns" sessions write the AI's own
-- Pokemon only: the player really uses moves and really switches.
--
-- Controlled RNG, written to gRngValue as Random() is entered:
--   BattleAI_SetupAIData          the doubles target flank (row.aim by battler)
--   Cmd_get_ability               the species guess for a two-Ability target
--   Cmd_if_random_less_than       row.roll, or 255 so no branch is taken
--   BattleAI_ChooseMoveOrAction   0, so a tie takes the lowest move slot
--
-- Records, one per line:
--   route|what|...                 entry evidence
--   phase|what|n                   progress only, for run.py's stall check
--   row|name
--   flags|battler|gBattleTypeFlags|aiFlags|trainer|table aiFlags
--   cmd|battler|target|move|command|script address|5 operand bytes|value read
--   saw|battler|move|value         what get_weather left for the next if_equal
--   lookup|kind|battler|move|input|output|script advance|unpoisoned byte
--   decide|battler|weather|score0|score1|score2|score3|target
--   mon|battler|... (see logMons)
--   history|battler|slot|8 moves|party index     the AI's record of a player slot
--   party|battler|party indexes
--   chosen|battler|move
--   after|battler|hp|maxhp
-- Floor sessions also:
--   route|roster|floor|battle|challenge|floors cleared|type flags|layout|
--       name bytes|battle type,facility class|enemy party (600 bytes, hex)
--   route|outcome|gBattleOutcome|type flags
--   route|cleared|floors cleared

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local FLAG_SYS_POKEMON_GET = 0x828
local TRAINER_SIZE, TRAINER_MON_SIZE, BATTLE_MON_SIZE = 0x28, 16, 0x58
local ATTACK, DEFENSE, SPEED, SPATK, SPDEF, MOVES, STAGES = 0x02, 0x04, 0x06, 0x08, 0x0A, 0x0C, 0x18
local ABILITY, TYPE1, TYPE2, PP, HP, MAXHP, ITEM, STATUS1, STATUS2 = 0x20, 0x21, 0x22, 0x24, 0x28, 0x2C, 0x2E, 0x4C, 0x50
local WEATHER_DURATION = 0x28 -- in struct WishFutureKnock
local AI_STRUCT, AI_HISTORY = 0x14, 0x18 -- pointers in struct BattleResources
local HISTORY_PARTY_IDS = 0x2D -- the Definitive addition to struct BattleHistory
local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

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
local row, applied, decided, weatherPending = nil, false, {}, false

---------------------------------------------------------------------------
-- Battle state
---------------------------------------------------------------------------
local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end
local function resources(offset) return emu:read32(emu:read32(S.gBattleResources) + offset) end
local function aiStruct() return resources(AI_STRUCT) end
local function partyIndex(battler) return emu:read16(S.gBattlerPartyIndexes + 2 * battler) end

local function list(count, read)
    local values = {}
    for i = 0, count - 1 do values[#values + 1] = read(i) end
    return table.concat(values, ",")
end

local function logMons()
    for battler = 0, battlers - 1 do
        local function byte(offset) return emu:read8(mon(battler, offset)) end
        local function half(offset) return emu:read16(mon(battler, offset)) end
        log("mon", battler, half(0), byte(ABILITY), byte(TYPE1), byte(TYPE2), half(HP), half(MAXHP), half(SPEED),
            half(ATTACK), half(DEFENSE), half(SPATK), half(SPDEF), emu:read32(mon(battler, STATUS1)),
            emu:read32(mon(battler, STATUS2)), half(ITEM), list(8, function(i) return byte(STAGES + i) end),
            list(4, function(i) return half(MOVES + 2 * i) end), list(4, function(i) return byte(PP + i) end))
    end
end

local function logHistory(decider)
    local history = resources(AI_HISTORY)
    for slot = 0, 1 do
        log("history", decider, slot, list(8, function(i) return emu:read16(history + 16 * slot + 2 * i) end),
            emu:read8(history + HISTORY_PARTY_IDS + slot))
    end
    log("party", decider, list(battlers, partyIndex))
end

local function applyRow()
    -- The AI's benched Pokemon faints for this row only, so that it scores a move
    -- instead of switching (the savestate is reloaded afterwards).
    if row.benchless then emu:write16(S.gEnemyParty + 100 + 86, 0) end
    if row.weather then
        emu:write16(S.gBattleWeather, row.weather)
        emu:write8(S.gWishFutureKnock + WEATHER_DURATION, 5)
    end
    if CFG.orFlags then emu:write32(S.gBattleTypeFlags, emu:read32(S.gBattleTypeFlags) | CFG.orFlags) end
    -- A preloaded history belongs to the Pokemon in the slot now, before any
    -- row.partyIndex stands in for a switch.
    for slot, moves in pairs(row.history or {}) do
        local history = resources(AI_HISTORY)
        for i = 1, 8 do emu:write16(history + 16 * slot + 2 * (i - 1), moves[i] or 0) end
        if CFG.stampHistory then emu:write8(history + HISTORY_PARTY_IDS + slot, partyIndex(2 * slot)) end
    end
    for battler, move in pairs(row.lastMove or {}) do emu:write16(S.gLastMoves + 2 * battler, move) end
    for battler, index in pairs(row.partyIndex or {}) do
        emu:write16(S.gBattlerPartyIndexes + 2 * battler, index)
    end
    for battler, state in pairs(row.mons or {}) do
        local function byte(offset, value) emu:write8(mon(battler, offset), value) end
        local function half(offset, value) emu:write16(mon(battler, offset), value) end
        half(0, state.species)
        byte(ABILITY, state.ability)
        byte(TYPE1, state.types[1])
        byte(TYPE2, state.types[2])
        half(SPEED, state.speed)
        for _, offset in ipairs({ATTACK, DEFENSE, SPATK, SPDEF}) do half(offset, state.stats) end
        for i = 0, 6 do byte(STAGES + i, 6) end
        byte(STAGES + 7, state.evasion)
        half(HP, emu:read16(mon(battler, MAXHP)) * state.hp // 100)
        half(ITEM, 0)
        emu:write32(mon(battler, STATUS1), state.status1)
        emu:write32(mon(battler, STATUS2), state.status2)
        for slot = 1, 4 do
            half(MOVES + 2 * (slot - 1), state.moves[slot] or 0)
            byte(PP + slot - 1, state.moves[slot] and 20 or 0)
        end
    end
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function within(address, range) return address >= range[1] and address < range[2] end

-- Make the next Random() return value: the inverse of ISO_RANDOMIZE1.
local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local POISON = 0xEE -- no move has this effect, power or type
local MOVES_COUNT, BATTLE_MOVE_SIZE = 355, 12
local pending

local function startLookup(kind, offset)
    if not row then return end
    local ai = aiStruct()
    pending = {kind = kind, at = emu:read32(S.sAIScriptPtr), move = emu:read16(ai + 2),
               input = emu:read32(ai + 8), natural = "-"}
    -- For an ID past the table, mark the byte an unchecked lookup would read,
    -- so that it cannot pass by happening to hold the right value.
    if pending.input >= MOVES_COUNT then
        local address = S.gBattleMoves + BATTLE_MOVE_SIZE * pending.input + offset
        pending.address, pending.natural = address, emu:read8(address)
        emu.memory.cart0:write8(address - 0x08000000, POISON)
        assert(emu:read8(address) == POISON, "lookup poison did not take")
    end
end

local function finishLookup()
    if not pending then return end
    log("lookup", pending.kind, emu:read8(S.gBattlerAttacker), pending.move, pending.input,
        emu:read32(aiStruct() + 8), emu:read32(S.sAIScriptPtr) - pending.at, pending.natural)
    if pending.address then emu.memory.cart0:write8(pending.address - 0x08000000, pending.natural) end
    pending = nil
end

-- The value each watched command is about to read.
local function commandValue(name, operand)
    local attacker, target = emu:read8(S.gBattlerAttacker), emu:read8(S.gBattlerTarget)
    if name == "score" then
        local ai = aiStruct()
        return emu:read8(ai + 4 + emu:read8(ai + 1))
    elseif name == "get_type" then -- 0 target type1, 1 user type1, 2 target type2, 3 user type2
        local battler = operand[1] % 2 == 1 and attacker or target
        return emu:read8(mon(battler, operand[1] >= 2 and TYPE2 or TYPE1))
    end
    local battler = operand[1] == 1 and attacker or target
    if name == "stat_more" then return emu:read8(mon(battler, STAGES + operand[2])) end
    if name == "if_status" or name == "if_not_status" then return emu:read32(mon(battler, STATUS1)) end
    return 0
end

local COMMANDS = {score = "Cmd_score", get_type = "Cmd_get_type", stat_more = "Cmd_if_stat_level_more_than",
                  if_status = "Cmd_if_status", if_not_status = "Cmd_if_not_status",
                  has_effect = "Cmd_if_has_move_with_effect",
                  lacks_effect = "Cmd_if_doesnt_have_move_with_effect"}

local route = {menus = 0, battles = 0, outcomes = 0}

local function setBreakpoints()
    for name, symbol in pairs(COMMANDS) do
        emu:setBreakpoint(function()
            if not row then return end
            local at, ai = emu:read32(S.sAIScriptPtr), aiStruct()
            local operand = {}
            for i = 1, 5 do operand[i] = emu:read8(at + i) end
            log("cmd", emu:read8(S.gBattlerAttacker), emu:read8(S.gBattlerTarget), emu:read16(ai + 2), name, at,
                operand[1], operand[2], operand[3], operand[4], operand[5], commandValue(name, operand))
        end, S[symbol])
    end

    emu:setBreakpoint(function()
        local at = emu:read32(S.sAIScriptPtr)
        if at >= S.AI_CV_SemiInvulnerable5 and at < S.AI_CV_SemiInvulnerable_TryEncourage then
            startLookup("effect", 0)
        end
    end, S.Cmd_get_move_effect_from_result)
    emu:setBreakpoint(function()
        startLookup("power", 1)
        if row and row.typeLast then
            emu:write16(S.gLastMoves + 2 * emu:read8(S.gBattlerTarget), row.typeLast)
        end
    end, S.Cmd_get_move_power_from_result)
    emu:setBreakpoint(function() startLookup("type", 2) end, S.Cmd_get_move_type_from_result)
    for _, name in ipairs({"Cmd_if_not_equal", "Cmd_if_in_bytes", "Cmd_if_not_in_bytes"}) do
        emu:setBreakpoint(finishLookup, S[name])
    end

    emu:setBreakpoint(function()
        if row and not applied then
            applyRow()
            applied = true
        end
    end, S.BattleAI_SetupAIData)

    emu:setBreakpoint(function()
        if not row then return end
        local trainer = emu:read16(S.gTrainerBattleOpponent_A)
        log("flags", emu:read8(S.gActiveBattler), emu:read32(S.gBattleTypeFlags), emu:read32(aiStruct() + 0xC),
            trainer, emu:read32(S.gTrainers + TRAINER_SIZE * trainer + 0x1C))
    end, S.BattleAI_ChooseMoveOrAction)

    emu:setBreakpoint(function() weatherPending = true end, S.Cmd_get_weather)
    emu:setBreakpoint(function()
        finishLookup()
        if not weatherPending then return end
        weatherPending = false
        local ai = aiStruct()
        log("saw", emu:read8(S.gBattlerAttacker), emu:read16(ai + 2), emu:read32(ai + 8))
    end, S.Cmd_if_equal)

    emu:setBreakpoint(function()
        if not row then return end
        local caller = emu:readRegister("lr") & ~1
        local sites = CFG.sites
        if row.natural then
            -- Nothing forced: record the decision and let the game roll.
            if not within(caller, sites.BattleAI_ChooseMoveOrAction) then return end
        end
        if within(caller, sites.BattleAI_SetupAIData) then
            force(row.aim and row.aim[emu:read8(S.gActiveBattler)] or 0)
        elseif within(caller, sites.Cmd_get_ability) then
            force(row.foeGuess or 1)
        elseif within(caller, sites.Cmd_if_random_less_than) then
            force(row.roll or 255)
        elseif within(caller, sites.BattleAI_ChooseMoveOrAction) then
            if not row.natural then force(0) end
            local ai, battler = aiStruct(), emu:read8(S.gActiveBattler)
            log("decide", battler, emu:read16(S.gBattleWeather), emu:read8(ai + 4), emu:read8(ai + 5),
                emu:read8(ai + 6), emu:read8(ai + 7), emu:read8(S.gBattlerTarget))
            logMons()
            logHistory(battler)
            decided[battler] = true
        end
    end, S.Random)

    -- Entry evidence.
    if CFG.entry == "tower" then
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
        if CFG.plan then
            emu:setBreakpoint(function()
                route.outcomes = route.outcomes + 1
                log("route", "outcome", emu:read8(S.gBattleOutcome), emu:read32(S.gBattleTypeFlags))
            end, S.CB2_EndTrainerTowerBattle)
        end
    end
    emu:setBreakpoint(function() log("route", "trainerbattle") end, S.StartTrainerBattle)
end

---------------------------------------------------------------------------
-- Setup
---------------------------------------------------------------------------
local lastMessage = ""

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

local function patchTrainer()
    for i, member in ipairs(CFG.foes) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, member.level)
        emu:write16(at + 4, member.species)
        for move = 1, 4 do emu:write16(at + 6 + 2 * (move - 1), member.moves[move] or 0) end
    end
    local entry = S.gTrainers + TRAINER_SIZE * CFG.trainer
    local function patch(offset, value)
        emu.memory.cart0:write8(entry - 0x08000000 + offset, value)
        assert(emu:read8(entry + offset) == value, "trainer patch did not take")
    end
    assert(emu:read8(entry + 0x18) == (CFG.doubles and 1 or 0), "wrong kind of trainer")
    patch(0x00, 1) -- F_TRAINER_PARTY_CUSTOM_MOVESET
    for i = 0, 7 do patch(0x10 + i, 0) end -- items
    for i = 0, 3 do patch(0x1C + i, (CFG.tableFlags >> (8 * i)) & 0xFF) end -- aiFlags
    patch(0x20, #CFG.foes)
    for i = 0, 3 do patch(0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
end

---------------------------------------------------------------------------
-- Walking the Trainer Tower
---------------------------------------------------------------------------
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
        -- Floor sessions: trainers stand where their scripts left them. A tile
        -- that refuses two steps is one of them; go round it.
        local nx, ny = position()
        if CFG.plan and nx == x and ny == y and not arrived() then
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
    local lobby, floor = CFG.lobby, CFG.floor or CFG.plan[1]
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
    -- Labelled fixture for the floor sessions: the Tower does not heal between
    -- floors, and the rows assume the party is whole and in its first order.
    if CFG.plan then
        call("HealPlayerParty")
        log("route", "healed", emu:read8(save() + 5))
    end
    walk("the battle trigger", floor.grid, floor.trigger[1], floor.trigger[2], function()
        local x, y = position()
        return x == floor.trigger[1] and y == floor.trigger[2]
    end)
    local x, y = position()
    log("route", "trigger", x, y)
end

local function enterTower()
    enterLobbyAndClimb()
    toTrigger(CFG.floor)
    pressUntil("the battle", function() return isCb2("BattleMainCB2") end)
end

local function startBattle()
    givePlayer()
    if CFG.entry == "tower" then
        enterTower()
    else
        patchTrainer()
        emu:write16(S.gTrainerBattleOpponent_A, CFG.trainer)
        emu:write32(S.gRngValue, BATTLE_SEED)
        call("StartTrainerBattle")
        waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
    end
end

---------------------------------------------------------------------------
-- Actions
---------------------------------------------------------------------------
local function message()
    local text = {}
    for i = 0, 119 do
        local c = emu:read8(S.gDisplayedStringBattle + i)
        if c == 0xFF then break end
        if c >= 0xBB and c <= 0xD4 then text[#text + 1] = string.char(65 + c - 0xBB)
        elseif c >= 0xD5 and c <= 0xEE then text[#text + 1] = string.char(97 + c - 0xD5)
        elseif c == 0xAB then text[#text + 1] = "!"
        elseif c == 0x00 or c >= 0xFA then text[#text + 1] = " " end
    end
    return table.concat(text)
end

local function controller(battler, name)
    return emu:read32(S.gBattlerControllerFuncs + 4 * battler) == S[name] + 1
end

-- B advances any message that waits for a button and does nothing on the first
-- action menu; the second battler's menu is returned as soon as it appears.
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

local function toActionMenu(battler)
    advanceUntil("action menu of battler " .. battler, function()
        return isCb2("BattleMainCB2") and controller(battler, "HandleInputChooseAction")
    end)
    wait(30)
end

local function chooseMove(battler, slot)
    toActionMenu(battler)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    if slot % 2 == 1 then press(RIGHT) end
    if slot >= 2 then press(DOWN) end
    press(A, 10)
end

-- The first Pokemon not in battle replaces the given battler's.
local function switchMon(battler)
    toActionMenu(battler)
    press(LEFT) press(DOWN) press(A)
    waitFor("party menu", 600, function() return not isCb2("BattleMainCB2") end)
    wait(90)
    press(DOWN)
    if CFG.doubles then press(DOWN) end
    press(A, 40)
    press(A, 10)
    waitFor("return to battle", 900, function() return isCb2("BattleMainCB2") end)
end

local function awaitDecisions()
    advanceUntil("AI decision", function()
        for _, battler in ipairs(aiBattlers) do
            if not decided[battler] then return false end
        end
        return true
    end)
    wait(40) -- the choice reaches gChosenMoveByBattler on a later frame
    for _, battler in ipairs(aiBattlers) do
        log("chosen", battler, emu:read16(S.gChosenMoveByBattler + 2 * battler))
    end
end

local function newRow(spec)
    row, applied, decided, weatherPending = spec, false, {}, false
    log("row", spec.name)
end

---------------------------------------------------------------------------
-- Sessions
---------------------------------------------------------------------------
-- Battle setup also enters BattleAI_SetupAIData, before the parties are loaded,
-- so no row may be active until the player's Pokemon has been sent out.
local function startToSendOut()
    startBattle()
    advanceUntil("send out", function() lastMessage = message() return lastMessage:find("^Go!") ~= nil end)
    assert(not next(decided), "the AI decided before the first row")
end

local function playRows()
    startToSendOut()
    log("route", "savestate", emu:read32(S.gBattleTypeFlags))
    local state = emu:saveStateBuffer()
    assert(state and #state > 0, "no savestate")
    for _, spec in ipairs(CFG.rows) do
        assert(emu:loadStateBuffer(state), "savestate did not load")
        newRow(spec)
        awaitDecisions()
        if spec.execute then
            chooseMove(0, 0)
            row = nil -- write and record nothing more
            toActionMenu(0)
            log("after", 1, emu:read16(mon(1, HP)), emu:read16(mon(1, MAXHP)))
        end
    end
end

local function playTurns()
    startToSendOut()
    newRow(CFG.rows[1])
    awaitDecisions()
    for i = 2, #CFG.rows do
        local actions = CFG.rows[i - 1].action
        for battler = 0, 2, 2 do
            local action = actions[battler]
            if action == "switch" then switchMon(battler)
            elseif action then chooseMove(battler, action == "protect" and 1 or 0) end
        end
        newRow(CFG.rows[i])
        awaitDecisions()
    end
end

---------------------------------------------------------------------------
-- Several floors (floors.py)
---------------------------------------------------------------------------
local TOWER_CHALLENGE_ID, TOWER_RECORDS, TOWER_RECORD_SIZE, FLOORS_CLEARED = 0x3D34, 0x3D38, 12, 8
local SAVE_LAYOUT, UP_STAIRS = 0x32, {15, 6}

local function floorsCleared()
    local challenge = emu:read32(save() + TOWER_CHALLENGE_ID)
    return emu:read8(save() + TOWER_RECORDS + TOWER_RECORD_SIZE * challenge + FLOORS_CLEARED)
end

local function logRoster(floor, battle)
    local opponent = emu:read32(S.sTrainerTowerOpponent)
    local party = {}
    for i = 0, 599 do party[#party + 1] = string.format("%02x", emu:read8(S.gEnemyParty + i)) end
    log("route", "roster", floor, battle, emu:read32(save() + TOWER_CHALLENGE_ID), floorsCleared(),
        emu:read32(S.gBattleTypeFlags), emu:read16(save() + SAVE_LAYOUT),
        list(11, function(i) return emu:read8(opponent + i) end),
        list(2, function(i) return emu:read8(opponent + 0x3C + i) end), table.concat(party))
end

-- Win with button input. The only write is the labelled fixture: the opposing
-- active Pokemon's HP is set to 1 before the player chooses.
local function fight()
    local wanted, away = route.outcomes + 1, 0
    for _ = 1, 3000 do
        if route.outcomes >= wanted then return end
        if isCb2("BattleMainCB2") then
            away = 0
            local choosing
            for player = 0, battlers - 1, 2 do
                if controller(player, "HandleInputChooseAction") then
                    for foe = 1, battlers - 1, 2 do
                        if emu:read16(mon(foe, HP)) > 1 then emu:write16(mon(foe, HP), 1) end
                    end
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
            local fainted = emu:read16(mon(0, HP)) == 0 or (CFG.plan and battlers == 4 and emu:read16(mon(2, HP)) == 0)
            if away > 6 and fainted then -- the party menu after a player Pokemon fainted
                press(DOWN) press(A, 30) press(A, 60)
            else
                wait(20)
            end
        end
    end
    fail("the battle did not end")
end

local function playFloors()
    givePlayer()
    enterLobbyAndClimb()
    for number, floor in ipairs(CFG.plan) do
        if number > 1 then
            walk("the up stairs", CFG.plan[number - 1].after, UP_STAIRS[1], UP_STAIRS[2],
                 function() return onMap(floor.map) end, LEFT)
            waitFor("the next floor", 900, function() return onMap(floor.map) and isCb2("CB2_Overworld") end)
            wait(180)
        end
        battlers = floor.doubles and 4 or 2
        aiBattlers = floor.doubles and {1, 3} or {1}
        toTrigger(floor)
        for index, battle in ipairs(floor.battles) do
            local started = route.outcomes + 1
            pressUntil("battle " .. index, function()
                return route.battles >= started and isCb2("BattleMainCB2")
            end)
            advanceUntil("send out", function() lastMessage = message() return lastMessage:find("^Go!") ~= nil end)
            logRoster(number, index)
            log("route", "savestate", emu:read32(S.gBattleTypeFlags))
            local state = emu:saveStateBuffer()
            assert(state and #state > 0, "no savestate")
            for _, spec in ipairs(battle.rows) do
                assert(emu:loadStateBuffer(state), "savestate did not load")
                newRow(spec)
                awaitDecisions()
            end
            assert(emu:loadStateBuffer(state), "savestate did not load")
            newRow({name = battle.native, natural = true})
            awaitDecisions()
            row = nil
            fight()
        end
        waitFor("the floor script to end", 1800, function()
            return isCb2("CB2_Overworld") and emu:read8(S.sLockFieldControls) == 0
        end)
        wait(60)
        log("route", "cleared", floorsCleared())
        emu:screenshot(CFG.dir .. "/floor" .. number .. ".png")
    end
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    if CFG.plan then playFloors() elseif CFG.turns then playTurns() else playRows() end
    emu:screenshot(CFG.dir .. "/end.png")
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
