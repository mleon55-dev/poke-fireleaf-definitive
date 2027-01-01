-- Multi-strike contact status, autorun inside mGBA 0.11. run.py prepends a CFG
-- table (scenario names, symbols, stub bytes, roll sites, run folder).
--
-- One new game is started with no save file, one savestate is taken in the
-- overworld, and every scenario starts from it. Only setup (party, battle start)
-- calls game functions. Every choice is button input through the battle menus and
-- party menu, and the battle's own move, Ability and move-effect handlers run.
--
-- Writes made by the fixture, and nothing else:
--   * gRngValue as Random() is entered from a named function, to decide a roll.
--   * gRngValue before the Pokemon are made and before the battle starts.
--   * "asleep": the attacker's party status word, before the battle.
--   * trainer battles: the Twins' table entry in the emulator's copy of the ROM,
--     pointed at a two Pokemon custom moveset party in EWRAM.
--   * "link-*": BATTLE_TYPE_LINK while the measured move runs move-end and
--     effect commands, cleared before any controller command.
--   * "multi-*": BATTLE_TYPE_LINK and BATTLE_TYPE_MULTI the same way, and also
--     cleared as the next strike's critcalc is entered. Set on entry to
--     Cmd_moveend and Cmd_seteffectwithchance while no controller command is
--     pending; cleared on entry to PrepareBufferDataTransfer, Cmd_critcalc and
--     HandleAction_ActionFinished.
--   * "ko-defender", "roughskin-ko-*": the party HP word of the holder or the
--     attacker, before the battle.
--
-- Records, one per line. "phase" is 1 while the measured move runs. Status, HP,
-- species and Ability lists are battlers 0 to 3.
--   scenario|name
--   msg|phase|text                              each new battle message
--   rand|phase|return address|forced            each Random() call made by game logic
--   before|attacker|chosen move|battle flags|status x4|hp x4|species x4|ability x4|attacker types x2|attacker moves x4
--   called|attacker|target|chosen move|current move|move slot      a called multi-hit move starting
--   hit|attacker|target|chosen move|current move|target HP        each hit, as damage is finalised
--   effect|attacker|target|MOVE_EFFECT_BYTE|ability flag|last Ability   each SetMoveEffect
--   final|MOVE_EFFECT_BYTE|link flag|multi-hit counter|attacker|target  Cmd_seteffectwithchance
--   after|status x4|hp x4                       when the measured move has finished; after a
--                                               knockout of the attacker, the bench Pokemon is in
--   menu|status x4|hp x4                        when the measured turn is chosen, and at the next menu
--   end|battle outcome                          wild battles, after running away
--   continued|1                                 trainer battles, at the next menu
-- Follow-up cases only, during the measured move:
--   state|strike or final|attacker HP|target HP|Substitute HP|Substitute flag|
--         attacker status|target status|Ability rolls so far|double, link, multi flags
--   damage|battler role (0 target, 1 attacker)|amount|passive|HP before|Substitute HP before
--   guard|flags|MOVE_EFFECT_BYTE|multi-hit counter|final effect commands so far
--                                               each immunity check from Cmd_moveend
--   faint|battler role|attacker HP|target HP|strikes so far|final effect commands so far
--   replaced|species|hp                         the bench Pokemon at the next menu
--   error|scenario|text    done|1

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local RATTATA, PIKACHU, CLEFAIRY, SLOWBRO, SEADRA = 19, 25, 35, 80, 117
local MAGMAR, SNORLAX, UMBREON, SHROOMISH = 126, 143, 197, 306
local DOUBLE_KICK, TACKLE, TWINEEDLE, METRONOME, SPLASH = 24, 33, 41, 118, 150
local FURY_SWIPES, TRIPLE_KICK, SLEEP_TALK, FOCUS_PUNCH, SKILL_SWAP = 154, 167, 214, 264, 285
local ELECTABUZZ, SHARPEDO, SUBSTITUTE = 125, 331, 164
local BATTLE_TYPE_DOUBLE, BATTLE_TYPE_MULTI = 1 << 0, 1 << 6
local HITMARKER_PASSIVE_DAMAGE, STATUS2_SUBSTITUTE = 1 << 20, 1 << 24
local STATUS2, PARTY_HP = 0x50, 0x56
local DISABLE_STRUCT_SIZE, SUBSTITUTE_HP = 0x1C, 0x0A
local ABILITYEFFECT_IMMUNITY = 5
local FLAG_SYS_POKEMON_GET = 0x828
local BATTLE_TYPE_LINK = 1 << 1
local HITMARKER_STATUS_ABILITY_EFFECT = 1 << 13
local MOVE_EFFECT_BYTE = 3 -- index into gBattleCommunication
local PARTY_MON_SIZE, PARTY_STATUS = 100, 0x50
local BATTLE_MON_SIZE, SPECIES, MOVES, ABILITY, TYPES, HP, STATUS1 = 0x58, 0, 0x0C, 0x20, 0x21, 0x28, 0x4C
local TRAINER_TWINS_ELI_ANNE, TRAINER_SIZE = 484, 0x28
local TRAINER_MON_SIZE = 16 -- agbcc pads struct TrainerMonNoItemCustomMoves
local PARTY_SLOT_ID = 9 -- slotId in gPartyMenu

local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

---------------------------------------------------------------------------
-- Scenarios
---------------------------------------------------------------------------
-- ability: the values returned to the contact Ability's rolls, in order.
--   Static, Flame Body, Poison Point: 0 activates (Random() % 3), 1 does not.
--   Effect Spore: 0 activates (% 10), then & 3 picks 1 sleep, 2 poison, 3 paralysis.
-- The move's own secondary effect roll, after the last hit, always gets 0, which
-- passes any chance including the 1-in-100 of a 0% move ("effect" overrides it).
local function mon(species, level, moves, extra)
    local m = {species = species, level = level, moves = moves}
    for k, v in pairs(extra or {}) do m[k] = v end
    return m
end

local function slots(a, b, c, d) return {[0] = a, [1] = b, [2] = c, [3] = d} end
local function all(move) return slots(move, move, move, move) end
local first = {slot = 0}

-- A level 30 attacker in slot 0 against a level 40 wild Pokemon that only Splashes.
local function wild(move, ability, foe, attacker, effect)
    return {
        party = {mon(attacker or RATTATA, 30, {[0] = move})},
        foes = {mon(foe or PIKACHU, 40, all(SPLASH))},
        turns = {{[0] = first}},
        attacker = 0, ability = ability, effect = effect or 0,
    }
end

local SCENARIOS = {
    -- Retained regressions.
    ["double"] = wild(DOUBLE_KICK, {1, 0}),
    ["fury"] = wild(FURY_SWIPES, {1, 1, 1, 1, 0}),
    ["triple"] = wild(TRIPLE_KICK, {1, 1, 0}),
    -- Effect Spore puts the attacker to sleep on the first hit, ending the move.
    ["spore-sleep"] = wild(DOUBLE_KICK, {0, 1}, SHROOMISH),
    ["double-first"] = wild(DOUBLE_KICK, {0, 1}),
    ["single"] = wild(TACKLE, {0}),
    ["no-static"] = wild(DOUBLE_KICK, {1, 1}),
    ["synchronize"] = wild(DOUBLE_KICK, {1, 0}, PIKACHU, UMBREON, 1),
    ["twineedle"] = wild(TWINEEDLE, {}),

    -- Flame Body, Poison Point and Effect Spore on the final hit.
    ["flame-natural"] = wild(DOUBLE_KICK, {1, 0}, MAGMAR),
    ["poison-final"] = wild(DOUBLE_KICK, {1, 0}, SEADRA),
    ["poison-none"] = wild(DOUBLE_KICK, {1, 1}, SEADRA),
    ["spore-poison"] = wild(DOUBLE_KICK, {1, 0, 2}, SHROOMISH),
    ["spore-para"] = wild(DOUBLE_KICK, {1, 0, 3}, SHROOMISH),
    ["spore-none"] = wild(DOUBLE_KICK, {1, 1}, SHROOMISH),

    -- The foe attacks the player's Ability holder.
    ["foe-attack"] = {
        party = {mon(SEADRA, 40, {[0] = SPLASH})},
        foes = {mon(RATTATA, 30, all(DOUBLE_KICK))},
        turns = {{[0] = first}},
        attacker = 1, ability = {1, 0}, effect = 0,
    },

    -- Trainer double battle: the player's right Pokemon hits the foe's right one.
    ["trainer-double"] = {
        trainer = true,
        party = {mon(SNORLAX, 40, {[0] = SPLASH}), mon(RATTATA, 30, {[0] = DOUBLE_KICK})},
        foes = {mon(SLOWBRO, 40, all(SPLASH)), mon(SEADRA, 40, all(SPLASH))},
        turns = {{[0] = first, [2] = {slot = 0, target = 3}}},
        attacker = 2, ability = {1, 0}, effect = 0,
    },
    -- Trainer double battle: the foe's left Pokemon hits the player's right one.
    ["trainer-double-foe"] = {
        trainer = true,
        party = {mon(SNORLAX, 40, {[0] = SPLASH}), mon(SHROOMISH, 40, {[0] = SPLASH})},
        foes = {mon(RATTATA, 30, all(DOUBLE_KICK)), mon(SLOWBRO, 40, all(SPLASH))},
        turns = {{[0] = first, [2] = first}},
        attacker = 1, ability = {1, 0, 3}, effect = 0,
        aim = 2, -- the value given to the trainer AI's target roll: battler 2
    },

    -- Called moves. Metronome's and Sleep Talk's own checks run on the forced pick.
    ["metronome"] = {
        party = {mon(CLEFAIRY, 30, {[0] = METRONOME})},
        foes = {mon(SHROOMISH, 40, all(SPLASH))},
        turns = {{[0] = first}},
        attacker = 0, ability = {1, 0, 3}, effect = 0,
        metronome = DOUBLE_KICK - 1, -- (Random() & 0x1FF) + 1
    },
    ["sleeptalk"] = {
        party = {mon(RATTATA, 30, slots(SLEEP_TALK, FURY_SWIPES, FOCUS_PUNCH, SPLASH), {asleep = 5})},
        foes = {mon(SEADRA, 40, all(SPLASH))},
        turns = {{[0] = first}},
        attacker = 0, ability = {1, 1, 1, 1, 0}, effect = 0,
        sleeptalk = 1, -- Random() & 3: the slot holding Fury Swipes
    },
}

-- Skill Swap moves Magmar's Flame Body onto the wild Pikachu, which can be
-- burned, then Rattata switches in and attacks it.
local function swapped(ability)
    return {
        party = {mon(MAGMAR, 30, {[0] = SKILL_SWAP}), mon(RATTATA, 30, {[0] = DOUBLE_KICK})},
        foes = {mon(PIKACHU, 40, all(SPLASH))},
        turns = {{[0] = first}, {[0] = {switch = 1}}, {[0] = first}},
        attacker = 0, ability = ability, effect = 0,
    }
end
SCENARIOS["flame-swap"] = swapped({1, 0})
SCENARIOS["flame-none"] = swapped({1, 1})

-- The same fixtures with the battle flagged as a link battle during the move.
for _, name in ipairs({"double", "fury", "spore-sleep", "single", "twineedle", "poison-final"}) do
    local copy = {link = true}
    for k, v in pairs(SCENARIOS[name]) do copy[k] = v end
    SCENARIOS["link-" .. name] = copy
end

-- Follow-up cases. "trace" adds the per-strike records. "ending" is how the
-- battle goes on: "won" (the holder faints) or "replace" (the attacker faints
-- and the bench Snorlax comes in); otherwise the player runs away.
local function follow(name, scenario)
    scenario.trace = true
    SCENARIOS[name] = scenario
end

local koDefender = wild(DOUBLE_KICK, {1, 0})
koDefender.foes[1].hp = 20
koDefender.ending = "won"
follow("ko-defender", koDefender)

local function roughSkin(move, hp)
    return {
        party = {mon(RATTATA, 30, {[0] = move}, {hp = hp}), mon(SNORLAX, 40, {[0] = SPLASH})},
        foes = {mon(SHARPEDO, 40, all(SPLASH))},
        turns = {{[0] = first}},
        attacker = 0, ability = {}, effect = 0, ending = "replace",
    }
end
follow("roughskin-ko-early", roughSkin(FURY_SWIPES, 9))
follow("roughskin-ko-last", roughSkin(DOUBLE_KICK, 6))

-- Turn 1: the attacker Splashes while the faster holder uses its move.
local function substituted(move, holder, holderMove, ability)
    return {
        party = {mon(RATTATA, 30, {[0] = move, [1] = SPLASH})},
        foes = {mon(holder, 40, all(holderMove))},
        turns = {{[0] = {slot = 1}}, {[0] = first}},
        attacker = 0, ability = ability, effect = 0,
    }
end
follow("sub-holds", substituted(DOUBLE_KICK, ELECTABUZZ, SUBSTITUTE, {0, 0})) -- a roll would activate
follow("sub-holds-open", substituted(DOUBLE_KICK, ELECTABUZZ, SPLASH, {1, 0}))
-- "sub-breaks" expects the HP and damage of "fury". Every setup call lets the RNG
-- run on before the wild Pokemon is made, so it makes only fury's calls, and idles
-- with Focus Energy (slot 2, known at level 30) rather than a Splash set for it.
-- The forced critical hit roll still gives no critical hit.
local breaks = substituted(FURY_SWIPES, PIKACHU, SUBSTITUTE, {1, 1, 0})
breaks.party = {mon(RATTATA, 30, {[0] = FURY_SWIPES})}
breaks.turns = {{[0] = {slot = 2}}, {[0] = first}}
follow("sub-breaks", breaks)

for name, base in pairs({["multi-double"] = "trainer-double", ["multi-double-foe"] = "trainer-double-foe"}) do
    local copy = {link = true, multi = true}
    for k, v in pairs(SCENARIOS[base]) do copy[k] = v end
    follow(name, copy)
end

---------------------------------------------------------------------------
-- Logging and input
---------------------------------------------------------------------------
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

local current, shots = "boot", 0
local function shot(name)
    shots = shots + 1
    emu:screenshot(string.format("%s/%02d-%s-%s.png", CFG.dir, shots, current, name))
end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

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

local scenario
local battleStarted, measuring, phase, lastMessage = false, false, 0, ""
local function watchMessages()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", phase, text)
    end
end

local function field(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end

local function each(read)
    local values = {}
    for battler = 0, 3 do values[#values + 1] = read(battler) end
    return table.concat(values, "|")
end
local function statuses() return each(function(b) return emu:read32(field(b, STATUS1)) end) end
local function hps() return each(function(b) return emu:read16(field(b, HP)) end) end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function linkFlag() return emu:read32(S.gBattleTypeFlags) & BATTLE_TYPE_LINK end
local function setLinkFlag(on)
    local flags = emu:read32(S.gBattleTypeFlags)
    local mask = scenario.multi and (BATTLE_TYPE_LINK | BATTLE_TYPE_MULTI) or BATTLE_TYPE_LINK
    emu:write32(S.gBattleTypeFlags, on and (flags | mask) or (flags & ~mask))
end
local function guardFlags()
    return emu:read32(S.gBattleTypeFlags) & (BATTLE_TYPE_DOUBLE | BATTLE_TYPE_LINK | BATTLE_TYPE_MULTI)
end

local function within(address, range) return address >= range[1] and address < range[2] end

-- Make the next Random() return value: the inverse of ISO_RANDOMIZE1.
local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local abilityRolls = 0

-- The value this call must return, or nil to leave the RNG alone.
local function roll(caller)
    local sites = CFG.sites
    if scenario.aim and within(caller, sites.BattleAI_SetupAIData) then return scenario.aim end
    if phase ~= 1 then return end
    if within(caller, sites.Cmd_critcalc) then return 1 end -- no critical hit
    if within(caller, sites.Cmd_adjustnormaldamage) then return 0 end -- full damage
    if within(caller, sites.Cmd_accuracycheck) then return 0 end -- hit
    if within(caller, sites.Cmd_setmultihitcounter) then return 3 end -- both rolls: five hits
    if within(caller, sites.Cmd_metronome) then return scenario.metronome end
    if within(caller, sites.Cmd_trychoosesleeptalkmove) then return scenario.sleeptalk end
    if within(caller, sites.AbilityBattleEffects) then
        abilityRolls = abilityRolls + 1
        local value = scenario.ability[abilityRolls]
        if not value then log("error", current, "unexpected Ability roll " .. abilityRolls) end
        return value
    end
    if within(caller, sites.Cmd_seteffectwithchance) then return scenario.effect end
end

local function battlers()
    return emu:read8(S.gBattlerAttacker), emu:read8(S.gBattlerTarget)
end

local strikes, finals = 0, 0

local function hp(battler) return emu:read16(field(battler, HP)) end
local function substituteHp(battler)
    return emu:read8(S.gDisableStructs + DISABLE_STRUCT_SIZE * battler + SUBSTITUTE_HP)
end

local function state(point)
    if not scenario.trace then return end
    local attacker, target = battlers()
    local substituted = emu:read32(field(target, STATUS2)) & STATUS2_SUBSTITUTE
    log("state", point, hp(attacker), hp(target), substituteHp(target), substituted ~= 0 and 1 or 0,
        emu:read32(field(attacker, STATUS1)), emu:read32(field(target, STATUS1)), abilityRolls, guardFlags())
end

-- The battler a command's script argument names: BS_TARGET 0, BS_ATTACKER 1.
local function scriptBattler()
    local instruction = emu:read32(S.gBattlescriptCurrInstr)
    local role = emu:read8(instruction + 1)
    local attacker, target = battlers()
    return role, role == 1 and attacker or target, emu:read8(instruction + 2)
end

local function setTraceBreakpoints()
    local function tracing() return battleStarted and phase == 1 and scenario.trace end
    emu:setBreakpoint(function()
        if not tracing() or emu:read32(S.gBattleControllerExecFlags) ~= 0 then return end
        local role, battler = scriptBattler()
        local amount = emu:read32(S.gBattleMoveDamage)
        if amount >= 0x80000000 then amount = amount - 0x100000000 end
        log("damage", role, amount, emu:read32(S.gHitMarker) & HITMARKER_PASSIVE_DAMAGE ~= 0 and 1 or 0,
            hp(battler), substituteHp(battler))
    end, S.Cmd_datahpupdate)
    emu:setBreakpoint(function()
        if not tracing() then return end
        local role, battler, mode = scriptBattler()
        if mode ~= 0 or hp(battler) ~= 0 then return end
        local attacker, target = battlers()
        log("faint", role, hp(attacker), hp(target), strikes, finals)
    end, S.Cmd_tryfaintmon)
    -- The immunity check is the first call after the guarded write in Cmd_moveend.
    emu:setBreakpoint(function()
        if not tracing() or emu:readRegister("r0") & 0xFF ~= ABILITYEFFECT_IMMUNITY then return end
        if not within(emu:readRegister("lr") & ~1, CFG.moveend) then return end
        log("guard", guardFlags(), emu:read8(S.gBattleCommunication + MOVE_EFFECT_BYTE),
            emu:read8(S.gMultiHitCounter), finals)
    end, S.AbilityBattleEffects)
    emu:setBreakpoint(function()
        if battleStarted and scenario.multi and phase == 1 then setLinkFlag(false) end
    end, S.Cmd_critcalc)
end

local function setBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local caller = emu:readRegister("lr") & ~1
        -- The VBlank callers advance the RNG every frame and are left out.
        for _, range in ipairs(CFG.vblank) do
            if within(caller, range) then return end
        end
        local value = roll(caller)
        if value then force(value) end
        log("rand", phase, string.format("%08x", caller), value or "-")
    end, S.Random)

    emu:setBreakpoint(function()
        if not battleStarted or not measuring or phase ~= 0 then return end
        local turn = emu:read8(S.gCurrentTurnActionNumber)
        local attacker = scenario.attacker
        if emu:read8(S.gBattlerByTurnOrder + turn) ~= attacker then return end
        phase = 1
        local moves = {}
        for slot = 0, 3 do moves[#moves + 1] = emu:read16(field(attacker, MOVES + 2 * slot)) end
        log("before", attacker, emu:read16(S.gChosenMoveByBattler + 2 * attacker),
            emu:read32(S.gBattleTypeFlags), statuses(), hps(),
            each(function(b) return emu:read16(field(b, SPECIES)) end),
            each(function(b) return emu:read8(field(b, ABILITY)) end),
            emu:read8(field(attacker, TYPES)), emu:read8(field(attacker, TYPES + 1)),
            table.concat(moves, "|"))
    end, S.HandleAction_UseMove)

    emu:setBreakpoint(function()
        if phase ~= 1 then return end
        if scenario.link then setLinkFlag(false) end
        log("after", statuses(), hps())
        phase = 2
    end, S.HandleAction_ActionFinished)

    emu:setBreakpoint(function()
        if phase ~= 1 then return end
        local chosen = emu:read16(S.gChosenMove)
        if chosen ~= METRONOME and chosen ~= SLEEP_TALK then return end
        local attacker, target = battlers()
        log("called", attacker, target, chosen, emu:read16(S.gCurrentMove), emu:read8(S.gCurrMovePos))
    end, S.Cmd_setmultihitcounter)

    emu:setBreakpoint(function()
        if phase ~= 1 then return end
        local attacker, target = battlers()
        log("hit", attacker, target, emu:read16(S.gChosenMove), emu:read16(S.gCurrentMove),
            emu:read16(field(target, HP)))
        state("strike")
        strikes = strikes + 1
    end, S.Cmd_adjustnormaldamage)

    emu:setBreakpoint(function()
        if phase ~= 1 then return end
        local attacker, target = battlers()
        log("effect", attacker, target, emu:read8(S.gBattleCommunication + MOVE_EFFECT_BYTE),
            (emu:read32(S.gHitMarker) & HITMARKER_STATUS_ABILITY_EFFECT) ~= 0 and 1 or 0,
            emu:read8(S.gLastUsedAbility))
    end, S.SetMoveEffect)

    -- In a link case the move-end and effect commands see a link battle. The
    -- flag is cleared before any controller command, which would otherwise wait
    -- for a link partner, and is set only while no command is running.
    local function arm()
        if scenario.link and phase == 1 and emu:read32(S.gBattleControllerExecFlags) == 0 then setLinkFlag(true) end
    end
    emu:setBreakpoint(function() if battleStarted then arm() end end, S.Cmd_moveend)
    emu:setBreakpoint(function()
        if not battleStarted then return end
        arm()
        if phase ~= 1 then return end
        local attacker, target = battlers()
        log("final", emu:read8(S.gBattleCommunication + MOVE_EFFECT_BYTE), linkFlag(),
            emu:read8(S.gMultiHitCounter), attacker, target)
        state("final")
        finals = finals + 1
    end, S.Cmd_seteffectwithchance)
    emu:setBreakpoint(function()
        if battleStarted and scenario.link and phase == 1 then setLinkFlag(false) end
    end, S.PrepareBufferDataTransfer)
    setTraceBreakpoints()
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
    error(string.format("timed out waiting for %s (callback2=%08x, message=%s)", what, cb2(), lastMessage))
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
local function patchTrainer(foes)
    for i, foe in ipairs(foes) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, foe.level)
        emu:write16(at + 4, foe.species)
        for slot = 0, 3 do emu:write16(at + 6 + 2 * slot, foe.moves[slot]) end
    end
    local entry = S.gTrainers + TRAINER_SIZE * TRAINER_TWINS_ELI_ANNE
    local function patch(offset, value)
        emu.memory.cart0:write8(entry - 0x08000000 + offset, value)
        assert(emu:read8(entry + offset) == value, "trainer patch did not take")
    end
    assert(emu:read8(entry + 0x18) == 1, "not a double battle trainer")
    patch(0x00, 1) -- F_TRAINER_PARTY_CUSTOM_MOVESET
    patch(0x20, #foes) -- partySize
    for i = 0, 3 do patch(0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    for i, member in ipairs(scenario.party) do
        call("ScriptGiveMon", member.species, member.level, 0)
        local at = S.gPlayerParty + (i - 1) * PARTY_MON_SIZE
        for slot = 0, 3 do
            if member.moves[slot] then call("SetMonMoveSlot", at, member.moves[slot], slot) end
        end
        if member.asleep then emu:write32(at + PARTY_STATUS, member.asleep) end
        if member.hp then emu:write16(at + PARTY_HP, member.hp) end
    end
    if scenario.trainer then
        patchTrainer(scenario.foes)
        emu:write16(S.gTrainerBattleOpponent_A, TRAINER_TWINS_ELI_ANNE)
    else
        local foe = scenario.foes[1]
        call("CreateScriptedWildMon", foe.species, foe.level, 0)
        for slot = 0, 3 do call("SetMonMoveSlot", S.gEnemyParty, foe.moves[slot], slot) end
        if foe.hp then emu:write16(S.gEnemyParty + PARTY_HP, foe.hp) end
    end
    emu:write32(S.gRngValue, BATTLE_SEED)
    battleStarted = true
    call(scenario.trainer and "StartTrainerBattle" or "StartScriptedWildBattle")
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

-- B advances any message that waits for a button.
local function toActionMenu(battler)
    for _ = 1, 100 do
        for _ = 1, 90 do
            if awaitingAction(battler) then wait(30) return end
            coroutine.yield()
        end
        press(B, 1)
    end
    shot("no-action-menu")
    error("battle never asked battler " .. battler .. " for an action; last message: " .. lastMessage)
end

local function chooseMove(battler, choice)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    if choice.slot & 1 == 1 then press(RIGHT) end
    if choice.slot & 2 == 2 then press(DOWN) end
    press(A, 10)
    if not choice.target then return end
    waitFor("target menu", 300, function() return controller(battler, "HandleInputChooseTarget") end)
    for _ = 1, 4 do
        if emu:read8(S.gMultiUsePlayerCursor) == choice.target then break end
        press(RIGHT)
    end
    assert(emu:read8(S.gMultiUsePlayerCursor) == choice.target, "could not select the target")
    press(A, 10)
end

-- In the party menu: pick the bench Pokemon and send it out.
local function pickFromParty(choice)
    wait(90)
    for _ = 1, 8 do
        if emu:read8(S.gPartyMenu + PARTY_SLOT_ID) == choice.switch then break end
        press(DOWN)
    end
    assert(emu:read8(S.gPartyMenu + PARTY_SLOT_ID) == choice.switch, "could not reach the bench Pokemon")
    press(A, 40) -- its submenu
    press(A, 40) -- SHIFT or SEND OUT
    waitFor("return from party menu", 600, function() return isCb2("BattleMainCB2") end)
end

local function chooseSwitch(choice)
    press(LEFT) press(UP) press(DOWN) press(A, 10)
    waitFor("party menu", 600, function() return not isCb2("BattleMainCB2") end)
    pickFromParty(choice)
end

local function chooseTurn(turn)
    for _, battler in ipairs({0, 2}) do
        local choice = turn[battler]
        if choice then
            toActionMenu(battler)
            if choice.switch then chooseSwitch(choice) else chooseMove(battler, choice) end
        end
    end
end

local function runAway()
    for _ = 1, 12 do
        press(LEFT) press(UP) press(DOWN) press(RIGHT) press(A, 30)
        for _ = 1, 100 do
            if isCb2("CB2_Overworld") then break end
            if awaitingAction(0) then break end
            press(B, 20)
        end
        if isCb2("CB2_Overworld") then break end
        wait(30)
    end
    waitFor("overworld after running", 3000, function() return isCb2("CB2_Overworld") end)
    wait(120)
    log("end", emu:read8(S.gBattleOutcome))
end

-- The attacker fainted: answer "Use next POKeMON?" with A, never with B, which
-- would try to flee, and send out the bench Pokemon.
local function replaceFainted()
    local function asked() return lastMessage:find("Use next", 1, true) end
    for _ = 1, 100 do
        for _ = 1, 90 do
            if not isCb2("BattleMainCB2") or asked() then break end
            coroutine.yield()
        end
        if not isCb2("BattleMainCB2") then break end
        if asked() then press(A, 30) else press(B, 1) end
    end
    waitFor("party menu after the faint", 600, function() return not isCb2("BattleMainCB2") end)
    pickFromParty({switch = 1})
end

-- The holder fainted: B through the experience messages back to the field.
local function winBattle()
    for _ = 1, 100 do
        if isCb2("CB2_Overworld") then break end
        press(B, 20)
    end
    waitFor("overworld after winning", 3000, function() return isCb2("CB2_Overworld") end)
    wait(120)
    log("end", emu:read8(S.gBattleOutcome))
end

local function playScenario()
    startBattle()
    for index, turn in ipairs(scenario.turns) do
        toActionMenu(0)
        if index == #scenario.turns then
            log("menu", statuses(), hps())
            measuring = true
        end
        chooseTurn(turn)
        wait(30)
    end
    if scenario.ending == "won" then
        winBattle()
        shot("after-winning")
        return
    end
    if scenario.ending == "replace" then replaceFainted() end
    toActionMenu(0)
    log("menu", statuses(), hps())
    if scenario.ending == "replace" then log("replaced", emu:read16(field(0, SPECIES)), hp(0)) end
    shot("menu-after-move")
    if scenario.trainer then
        log("continued", 1)
    else
        runAway()
    end
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    local state = emu:saveStateBuffer()
    assert(state and #state > 0, "no savestate")
    for _, name in ipairs(CFG.scenarios) do
        battleStarted, measuring, phase = false, false, 0
        strikes, finals = 0, 0
        current, lastMessage, abilityRolls = name, "", 0
        scenario = assert(SCENARIOS[name], "unknown scenario " .. name)
        assert(emu:loadStateBuffer(state), "savestate did not load")
        log("scenario", name)
        wait(10)
        local ok, err = pcall(playScenario)
        if not ok then log("error", name, err) end
    end
end)

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    watchMessages()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", current, err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
