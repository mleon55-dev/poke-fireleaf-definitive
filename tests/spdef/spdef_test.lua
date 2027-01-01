-- Level-up stat refresh in doubles, autorun inside mGBA 0.11. run.py prepends a
-- CFG table (the case, symbols, stub bytes, roll sites, log and screenshot
-- folder).
--
-- Fixture: a new game. The leveler is a Hypno, its partner a level 70 Machamp.
-- The Twins' table entry is patched in the emulator's copy of the ROM to read a
-- two Pokemon party from EWRAM: a level 70 Chansey (battler 1, knocked out for
-- the Exp. Points) and a level 18 Jolteon (battler 3) that attacks the Hypno
-- with BubbleBeam. "singles-level" patches the same entry to a single battle.
--
-- Doubles turns:
--   1  Hypno uses Amnesia, Machamp uses Splash. Jolteon attacks.
--   2  Machamp knocks out Chansey with Vital Throw, which moves last, so Jolteon
--      attacks first. Exp. Points are given and the Hypno levels up.
--   3  Both use Splash. Jolteon attacks again.
-- Singles turns:
--   1  Chansey uses Memento and faints. The Hypno levels up; Jolteon is sent out.
--   2  Hypno uses Splash. Jolteon attacks.
--
-- "switch-*" cases: a level 50 Snorlax holds the leveler's position and the
-- Hypno waits in party slot 2. Turn 1 switches the Hypno in from the party menu;
-- turns 2 and 3 are as above, without Amnesia. Jolteon uses Water Gun.
-- "transform-*" cases: the leveler is a Ditto. Turn 1 it uses Transform on the
-- Chansey, then uses the copied Splash. Jolteon (level 14) uses Water Gun.
--
-- The edge.py cases arrive as CFG.edge: the party with its IVs and personality,
-- both foes and every turn's menu choices. Their snapshots also record each
-- party member's identity and the Ability, types and personality in battle.
--
-- Only setup (new game, party, battle start) calls game functions. Moves and the
-- switch are chosen from the battle menus and the foes use their own AI controller. Chance
-- rolls are decided by writing gRngValue as Random() is entered from a named
-- function: the foe's target (the Hypno), no critical hit, full damage, accuracy
-- passes, no added effect.
--
-- Records, one per line. "tag" is "menuN" (each turn the player is asked to act),
-- "lvlN" (the level up box for level N, just after the battle copy), "awardN"
-- (the leveler's Nth Exp. Points command, before the party record changes),
-- "switched" (switch-in effects) or "transformed" (just after the copy).
--   party|tag|slot|level|exp|hp|maxHP|atk|def|speed|spatk|spdef
--   battler|tag|battler|partyIndex|level|hp|maxHP|atk|def|speed|spatk|spdef|8 stages
--   hit|attacker|target|move|attacker level|attacker spatk|target spdef|
--       target spdef stage|damage
--   picked|battler|party menu slot
--   switch|battler|old party index|new party index|species|spdef|level
--   transform|battler|target|party index|species|spdef|target spdef
--   award|battler|party index|exp|N
--   levelup|battler|party index
--   ident|tag|slot|species|personality                       (edge cases)
--   form|tag|battler|species|ability|type1|type2|personality (edge cases)
--   done|1

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local MACHAMP, CHANSEY, HYPNO, JOLTEON = 68, 113, 97, 135
local BUBBLE_BEAM, AMNESIA, SPLASH, VITAL_THROW, MEMENTO = 61, 133, 150, 233, 262
local SNORLAX, DITTO, WATER_GUN, TRANSFORM = 143, 132, 55, 144
local NUM_TASKS, TASK_SIZE = 16, 0x28
local FLAG_SYS_POKEMON_GET = 0x828
local TRAINER_TWINS_ELI_ANNE, TRAINER_SIZE = 484, 0x28
local TRAINER_MON_SIZE = 16 -- agbcc pads struct TrainerMonNoItemCustomMoves
local BATTLE_TYPE_LINK = 1 << 1
local BATTLE_MON_SIZE, PARTY_MON_SIZE = 0x58, 100
local ABILITY, TYPES, PERSONALITY = 0x20, 0x21, 0x48
local MON_DATA_HP_IV = 39 -- then Attack, Defense, Speed, Sp. Atk and Sp. Def
local ATK, STAGES, HP, LEVEL, MAXHP = 0x02, 0x18, 0x28, 0x2A, 0x2C
local STAGE_SPDEF = 5

local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

-- "at" is the leveler's battler: 0 (player's left) or 2 (player's right).
local SCENARIOS = {
    ["level-left"] = {at = 0, level = 10},
    ["level-right"] = {at = 2, level = 10},
    ["nolevel-left"] = {at = 0, level = 30},
    ["nolevel-right"] = {at = 2, level = 30},
    ["singles-level"] = {at = 0, level = 10, singles = true},
    -- The battle is flagged as a link battle while the faint is handled.
    ["link-right"] = {at = 2, level = 10, link = true},
    ["switch-left"] = {at = 0, level = 10, switch = true},
    ["switch-right"] = {at = 2, level = 10, switch = true},
    ["switch-right-nolevel"] = {at = 2, level = 30, switch = true},
    ["transform-left"] = {at = 0, level = 10, transform = true},
    ["transform-right"] = {at = 2, level = 10, transform = true},
    ["transform-right-nolevel"] = {at = 2, level = 30, transform = true},
}
local edge = CFG.edge
local scenario = edge and {at = edge.at, switch = edge.switch} or assert(SCENARIOS[CFG.scenario], "unknown scenario")
local FOE_SPECIES = edge and edge.foes[2][1] or JOLTEON
-- The leveler's party slot (index in gPlayerParty).
local SLOT = scenario.switch and 2 or scenario.at // 2
local LAST_SLOT = scenario.singles and 0 or scenario.switch and 2 or 1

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

local shots = 0
local function shot(name)
    shots = shots + 1
    emu:screenshot(string.format("%s/%02d-%s.png", CFG.dir, shots, name))
end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

---------------------------------------------------------------------------
-- Battle state
---------------------------------------------------------------------------
local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end

-- Species and experience sit in the encrypted growth substruct of the party record.
local function growthWord(record, offset)
    local personality = emu:read32(record)
    local order = personality % 24
    local growth = order < 6 and 0 or ({1, 1, 2, 3, 2, 3})[order % 6 + 1]
    return emu:read32(record + 32 + 12 * growth + offset) ~ personality ~ emu:read32(record + 4)
end
local function experience(record) return growthWord(record, 4) end

local function snapshot(tag)
    for slot = 0, LAST_SLOT do
        local record = S.gPlayerParty + PARTY_MON_SIZE * slot
        local fields = {emu:read8(record + 84), experience(record)}
        for offset = 86, 98, 2 do fields[#fields + 1] = emu:read16(record + offset) end
        log("party", tag, slot, table.unpack(fields))
    end
    for _, battler in ipairs(scenario.singles and {0} or {0, 2}) do
        local fields = {emu:read16(S.gBattlerPartyIndexes + 2 * battler), emu:read8(mon(battler, LEVEL)),
                        emu:read16(mon(battler, HP)), emu:read16(mon(battler, MAXHP))}
        for i = 0, 4 do fields[#fields + 1] = emu:read16(mon(battler, ATK + 2 * i)) end
        for i = 0, 7 do fields[#fields + 1] = emu:read8(mon(battler, STAGES + i)) end
        log("battler", tag, battler, table.unpack(fields))
    end
    if not edge then return end
    for slot = 0, LAST_SLOT do
        local record = S.gPlayerParty + PARTY_MON_SIZE * slot
        log("ident", tag, slot, growthWord(record, 0) & 0xFFFF, emu:read32(record))
    end
    for _, battler in ipairs({0, 2, 3}) do
        log("form", tag, battler, emu:read16(mon(battler, 0)), emu:read8(mon(battler, ABILITY)),
            emu:read8(mon(battler, TYPES)), emu:read8(mon(battler, TYPES + 1)), emu:read32(mon(battler, PERSONALITY)))
    end
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function setLinkFlag(on)
    local flags = emu:read32(S.gBattleTypeFlags)
    emu:write32(S.gBattleTypeFlags, on and (flags | BATTLE_TYPE_LINK) or (flags & ~BATTLE_TYPE_LINK))
end

local function within(address, range) return address >= range[1] and address < range[2] end

-- Make the next Random() return value: the inverse of ISO_RANDOMIZE1.
local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local function roll(caller)
    local sites = CFG.sites
    if within(caller, sites.BattleAI_SetupAIData) then return scenario.at end
    if within(caller, sites.Cmd_critcalc) then return 1 end
    if within(caller, sites.Cmd_adjustnormaldamage) then return 0 end
    if within(caller, sites.Cmd_accuracycheck) then return 0 end
    if within(caller, sites.Cmd_seteffectwithchance) then return 99 end
end

local battleStarted, hit, shownLevel = false, nil, 0
local awards, leaving = 0, nil

local function partyIndex(battler) return emu:read16(S.gBattlerPartyIndexes + 2 * battler) end

-- Experience commands, level ups, switches and Transform, as the game performs them.
local function transitionBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted or (emu:readRegister("r1") & 0xFF) ~= SLOT then return end
        awards = awards + 1
        log("award", emu:read8(S.gActiveBattler), SLOT, emu:readRegister("r2") & 0xFFFF, awards)
        snapshot("award" .. awards)
    end, S.BtlController_EmitExpUpdate)

    -- Cmd_getexp calls this once per level, on the leveler's party record.
    emu:setBreakpoint(function()
        if not battleStarted or not within(emu:readRegister("lr") & ~1, CFG.getexp) then return end
        local index = (emu:readRegister("r0") - S.gPlayerParty) // PARTY_MON_SIZE
        log("levelup", emu:read8(S.gActiveBattler), index)
    end, S.AdjustFriendship)

    emu:setBreakpoint(function()
        if not battleStarted then return end
        local battler = emu:read8(S.gBattlerByTurnOrder + emu:read8(S.gCurrentTurnActionNumber))
        if battler == 0 or battler == 2 then leaving = {battler, partyIndex(battler)} end
    end, S.HandleAction_Switch)
    emu:setBreakpoint(function()
        if not leaving then return end
        local battler, old = table.unpack(leaving)
        leaving = nil
        log("switch", battler, old, partyIndex(battler), emu:read16(mon(battler, 0)),
            emu:read16(mon(battler, ATK + 8)), emu:read8(mon(battler, LEVEL)))
        snapshot("switched")
    end, S.Cmd_switchineffects)

    emu:setBreakpoint(function()
        if not battleStarted or not within(emu:readRegister("lr") & ~1, CFG.transform) then return end
        local battler, target = emu:read8(S.gActiveBattler), emu:read8(S.gBattlerTarget)
        log("transform", battler, target, partyIndex(battler), emu:read16(mon(battler, 0)),
            emu:read16(mon(battler, ATK + 8)), emu:read16(mon(target, ATK + 8)))
        snapshot("transformed")
    end, S.BtlController_EmitResetActionMoveSelection)
end

local function setBreakpoints()
    transitionBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local caller = emu:readRegister("lr") & ~1
        for _, range in ipairs(CFG.vblank) do
            if within(caller, range) then return end
        end
        local value = roll(caller)
        if value then force(value) end
    end, S.Random)

    -- Each of Jolteon's attacks: the stats it is about to use, then the damage.
    local foe = scenario.singles and 1 or 3
    emu:setBreakpoint(function()
        local attacker = emu:read8(S.gBattlerByTurnOrder + emu:read8(S.gCurrentTurnActionNumber))
        if not battleStarted or attacker ~= foe or emu:read16(mon(foe, 0)) ~= FOE_SPECIES then return end
        hit = {before = emu:read16(mon(scenario.at, HP))}
    end, S.HandleAction_UseMove)

    emu:setBreakpoint(function()
        if hit and not hit.stats then
            local target = emu:read8(S.gBattlerTarget)
            hit.stats = {foe, target, emu:read16(S.gCurrentMove), emu:read8(mon(foe, LEVEL)),
                         emu:read16(mon(foe, ATK + 6)), emu:read16(mon(target, ATK + 8)),
                         emu:read8(mon(target, STAGES + STAGE_SPDEF))}
        end
    end, S.Cmd_damagecalc)

    emu:setBreakpoint(function()
        if not hit then return end
        local fields = hit.stats or {}
        fields[#fields + 1] = hit.before - emu:read16(mon(scenario.at, HP))
        log("hit", table.unpack(fields))
        hit = nil
    end, S.HandleAction_ActionFinished)

    -- The level up box opens right after the script's battle struct copy.
    emu:setBreakpoint(function()
        local level = emu:read8(S.gPlayerParty + PARTY_MON_SIZE * SLOT + 84)
        if level ~= shownLevel then
            shownLevel = level
            snapshot("lvl" .. level)
        end
    end, S.Cmd_drawlvlupbox)

    if scenario.link then
        -- No link partner exists, so clear the flag before a controller command.
        emu:setBreakpoint(function()
            setLinkFlag(true)
            log("linkflag", emu:read32(S.gBattleTypeFlags) & BATTLE_TYPE_LINK)
        end, S.Cmd_getexp)
        emu:setBreakpoint(function() setLinkFlag(false) end, S.PrepareBufferDataTransfer)
        emu:setBreakpoint(function() setLinkFlag(false) end, S.HandleTurnActionSelectionState)
    end
end

---------------------------------------------------------------------------
-- Setup
---------------------------------------------------------------------------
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
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
end

-- Point the Twins at a two Pokemon custom moveset party held in EWRAM.
local function patchTrainer()
    local jolteon = {JOLTEON, 18, BUBBLE_BEAM}
    if scenario.switch then jolteon = {JOLTEON, 18, WATER_GUN} end
    if scenario.transform then jolteon = {JOLTEON, 14, WATER_GUN} end
    local members = {{CHANSEY, 70, scenario.singles and MEMENTO or SPLASH}, jolteon}
    if edge then members = edge.foes end
    for i, member in ipairs(members) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, member[2])
        emu:write16(at + 4, member[1])
        for move = 0, 3 do emu:write16(at + 6 + 2 * move, member[3]) end
    end
    local entry = S.gTrainers + TRAINER_SIZE * TRAINER_TWINS_ELI_ANNE
    local function patch(offset, value)
        emu.memory.cart0:write8(entry - 0x08000000 + offset, value)
        assert(emu:read8(entry + offset) == value, "trainer patch did not take")
    end
    assert(emu:read8(entry + 0x18) == 1, "not a double battle trainer")
    patch(0x00, 1) -- F_TRAINER_PARTY_CUSTOM_MOVESET
    patch(0x20, #members) -- partySize
    for i = 0, 3 do patch(0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
    if scenario.singles then patch(0x18, 0) end
end

-- The edge cases fix every IV and personality, so their stats follow from CFG.
-- Retail's MON_DATA_IVS reads only the first byte, so each IV is set by itself.
local function createEdgeParty()
    for slot, member in ipairs(edge.party) do
        local record = S.gPlayerParty + (slot - 1) * PARTY_MON_SIZE
        call("CreateMonWithIVsPersonality", record, member.species, member.level, 0, member.personality)
        for i = 0, 5 do
            emu:write8(PARTY, (member.ivs >> (5 * i)) & 31) -- scratch until patchTrainer
            call("SetMonData", record, MON_DATA_HP_IV + i, PARTY)
        end
        call("CalculateMonStats", record)
        for i, move in ipairs(member.moves) do call("SetMonMoveSlot", record, move, i - 1) end
    end
    call("CalculatePlayerPartyCount")
end

local function createParty()
    local leveler = {HYPNO, scenario.level, {AMNESIA, SPLASH, 0, 0}}
    if scenario.transform then leveler = {DITTO, scenario.level, {TRANSFORM, 0, 0, 0}} end
    local partner = {MACHAMP, 70, {VITAL_THROW, SPLASH, 0, 0}}
    local party = {}
    party[SLOT + 1] = leveler
    if scenario.switch then party[scenario.at // 2 + 1] = {SNORLAX, 50, {SPLASH, SPLASH, 0, 0}} end
    if not scenario.singles then party[2 - scenario.at // 2] = partner end
    for _, member in ipairs(party) do call("ScriptGiveMon", member[1], member[2], 0) end
    for slot, member in ipairs(party) do
        for i, move in ipairs(member[3]) do
            call("SetMonMoveSlot", S.gPlayerParty + (slot - 1) * PARTY_MON_SIZE, move, i - 1)
        end
    end
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    if edge then createEdgeParty() else createParty() end
    patchTrainer()
    emu:write16(S.gTrainerBattleOpponent_A, TRAINER_TWINS_ELI_ANNE)
    emu:write32(S.gRngValue, BATTLE_SEED)
    battleStarted = true
    call("StartTrainerBattle")
    waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
end

---------------------------------------------------------------------------
-- Actions, through the ordinary battle menus
---------------------------------------------------------------------------
local function controller(battler, name)
    return emu:read32(S.gBattlerControllerFuncs + 4 * battler) == S[name] + 1
end

local function awaitingAction(battler)
    return isCb2("BattleMainCB2") and controller(battler, "HandleInputChooseAction")
end

-- B advances any message or level up box that waits for a button.
local function toActionMenu(battler)
    for _ = 1, 150 do
        for _ = 1, 90 do
            if awaitingAction(battler) then wait(30) return end
            coroutine.yield()
        end
        press(B, 1)
    end
    shot("no-action-menu")
    error("battle never asked for an action")
end

local function chooseMove(battler, slot, target)
    toActionMenu(battler)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    if slot == 1 then press(RIGHT) end
    press(A, 10)
    if not target then return end
    waitFor("target menu", 300, function() return controller(battler, "HandleInputChooseTarget") end)
    for _ = 1, 4 do
        if emu:read8(S.gMultiUsePlayerCursor) == target then break end
        press(RIGHT)
    end
    assert(emu:read8(S.gMultiUsePlayerCursor) == target, "could not select the target")
    press(A, 10)
end

local function findTask(name)
    for i = 0, NUM_TASKS - 1 do
        local task = S.gTasks + TASK_SIZE * i
        if emu:read8(task + 4) == 1 and emu:read32(task) == S[name] + 1 then return true end
    end
    return false
end

-- POKEMON on the action menu, a reserve in the party menu, then SHIFT.
local function chooseSwitch(battler, slot)
    local function cursor() return emu:read8(S.gPartyMenu + 9) end
    toActionMenu(battler)
    press(LEFT) press(UP) press(DOWN) press(A)
    waitFor("party menu", 900, function()
        return isCb2("CB2_UpdatePartyMenu") and findTask("Task_HandleChooseMonInput")
    end)
    wait(30)
    for _ = 1, 6 do
        if cursor() == slot then break end
        press(DOWN)
    end
    assert(cursor() == slot, "could not select the reserve")
    log("picked", battler, cursor())
    shot("party-menu")
    press(A, 10)
    waitFor("party selection window", 300, function() return findTask("Task_HandleSelectionMenuInput") end)
    wait(20)
    press(A, 10)
    waitFor("battle screen", 900, function() return isCb2("BattleMainCB2") end)
end

local menus = 0
local function turnMenu()
    toActionMenu(0)
    menus = menus + 1
    snapshot("menu" .. menus)
    shot("menu" .. menus)
end

local SPLASH_CHOICE = {slot = 1}

local function turn(choices)
    for _, battler in ipairs({0, 2}) do
        local choice = choices[battler]
        if choice and choice.switchTo then
            chooseSwitch(battler, choice.switchTo)
        elseif choice then
            chooseMove(battler, choice.slot, choice.target)
        end
    end
    wait(30)
end

local function play()
    local me, partner = scenario.at, 2 - scenario.at
    turnMenu()
    if edge then
        for _, choices in ipairs(edge.turns) do
            turn(choices)
            turnMenu()
        end
        return
    end
    if scenario.singles then
        turn({[0] = SPLASH_CHOICE})
        turnMenu()
        turn({[0] = SPLASH_CHOICE})
        turnMenu()
        return
    end
    local opening = {slot = 0} -- Amnesia
    if scenario.switch then opening = {switchTo = SLOT} end
    if scenario.transform then opening = {slot = 0, target = 1} end
    turn({[me] = opening, [partner] = SPLASH_CHOICE})
    turnMenu()
    turn({[me] = SPLASH_CHOICE, [partner] = {slot = 0, target = 1}})
    turnMenu()
    turn({[me] = SPLASH_CHOICE, [partner] = SPLASH_CHOICE})
    turnMenu()
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    startBattle()
    play()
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
