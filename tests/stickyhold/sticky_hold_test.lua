-- Sticky Hold knockout, autorun inside mGBA 0.11. run.py prepends a CFG table
-- (the case, symbols, stub bytes and log and screenshot folder).
--
-- Fixture: a new game, a Meowth that attacks and a Pidgey in reserve, and the
-- Youngster Ben trainer battle (Twins for doubles). The trainer's table entry is
-- patched in the emulator's copy of the ROM to read a custom party from EWRAM,
-- and Grimer's two Ability slots are set to Sticky Hold or Stench so the holder
-- and its control differ only in Ability. The knockout is chosen from the
-- ordinary battle menus and the foes use their own controller.
--
-- "*-grudge" cases have Grimer use Grudge on the first turn, while Meowth
-- Splashes, so Grudge is up when Meowth knocks it out on the second.
-- "*-nogrudge" is the same with Grimer using Splash.
--
-- "*-swap" cases start with Grimer on Stench and Meowth given Sticky Hold in
-- its species entry. On the first turn Meowth uses Skill Swap, so the game
-- itself hands Grimer the Ability. "*-noswap" Splashes instead.
--
-- "enemy-*" cases swap the sides: the foe's Meowth steals from the player's
-- Grimer. Retail lets a foe steal only in link, Battle Tower, e-Reader and
-- secret base battles, so the opponent is flagged as a secret base for the
-- length of SetMoveEffect. This is not a link battle.
--
-- "foe-*" cases are one turn of a double battle (Twins), with the foe flagged
-- the same way. The player's Grimer is on the right (battler 2) with a Nugget
-- and 1 HP; its teammate is on the left. Both act before the level 5 Rattata,
-- which knows Splash and the theft move. Random is fixed where the foe's AI
-- picks its target and move, so the game's own code picks Grimer and slot 1.
--   grudge / nogrudge  Grimer uses Grudge or Splash; the teammate Splashes.
--   swap / noswap      Grimer starts on Stench. The teammate, a Meowth given
--                      Sticky Hold, uses Skill Swap on it or Splashes.
-- The player has no reserve. The teammate then finishes the battle.
--
-- "*-roleplay" and "*-trace" cases: the foe's holder has a Nugget and gains
-- Sticky Hold in battle from the player's Meowth, which is given it in its
-- species entry and then steals from the holder. Both are ordinary trainer
-- battles, and the player's theft needs no flag.
--   roleplay  Grimer starts on Stench and has Role Play in all four slots; the
--             game's AI uses it on the first turn while Meowth Splashes.
--   trace     A Porygon, whose only Ability is Trace, leads the foe's party, so
--             the game runs Trace as it does for any lead.
--   -plain    Meowth keeps Pickup, which is then what the holder gains.
--
-- "enemy-*-roleplay" and "enemy-*-trace" cases are the same copies on the
-- enemy-* fixture: the player's holder has the Nugget and the foe's Meowth, given
-- Sticky Hold, is both the donor and the thief. Meowth's theft move is in its
-- first slot only, so the AI has no other choice.
--   roleplay  A level 50 Grimer on Stench with 1 HP uses Role Play from the menu
--             against a level 5 Meowth, which moves after it in the same turn.
--   trace     A level 10 Porygon leads the player's party and traces the level
--             50 Meowth, then Splashes.
--
-- "*-trace-switch" and "*-trace-replace" cases: the same Porygon does not lead
-- and comes in once play has started. The game runs the switch and Trace.
--   switch   An Electrode leads. Meowth's Shadow Punch hits it, so on the next
--            turn the trainer AI switches to Porygon, which Ghost moves cannot
--            touch and whose Brick Break beats Meowth. Random is fixed for that
--            one AI roll. The theft lands on Porygon in the same turn. The lead
--            has to be faster than Meowth: a battler's own action clears the
--            record of the move that hit it, which the AI reads.
--   replace  Meowth knocks out a Rattata lead with Body Slam, the trainer sends
--            Porygon out, and the theft comes on the next turn.
--
-- Records, one per line:
--   msg|text                          each new battle message
--   state|tag|hp,item,ability,species (x4)
--   sprites|tag|holderStillDrawn|id:battler:species:x:y ...|owned ids
--   pp|tag|move,pp (x4)               Meowth's moves; two-turn cases only
--   foepp|tag|move,pp (x4)            the attacking foe's moves; foe-* only
--   hit|attacker|target|move|slot|targetStatuses3|battleFlags
--                                     at the theft move's accuracy check, before
--                                     its PP is spent; foe-* only, with
--                                     state|hit and foepp|hit
--                                     (roleplay and trace cases too, without
--                                     foepp)
--   switchin|how|battler|outSpecies|outHp|inSpecies|inAbility
--                                     each foe switch or replacement, as the
--                                     newcomer's switch-in effects start;
--                                     *-trace-switch and *-trace-replace only
--   copy|route|holder|donor|holderAbility|donorAbility|holderItem
--                                     as Role Play or Trace is about to copy;
--                                     a Trace case also has state|entry
--   grudge|holderStatuses3            before the move under test; Grudge cases
--   after|hp0|hp1|hp2|hp3             as the move under test finishes
--   end|key=value                     read back after the battle
--   guard|flags|next|after|before     the Definitive script's link check: flags
--                                     while it ran, where it went, flags after
--   faintstep|flags                   the faint step after that check was reached
--   flagset|flag                      a game flag the fixture sets before battle
--   secretbase|opponent|now|flags     the opponent is flagged as a secret base as
--                                     the theft's effect is about to be set
--   restored|opponent                 put back once the move's script has ended
--
-- "link-<case>" runs <case> with BATTLE_TYPE_LINK set only while the link check
-- itself runs. It tests that branch, not a link battle.

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local MEOWTH, PIDGEY, RATTATA, GRIMER, SNORLAX = 52, 16, 19, 88, 143
local SPLASH, THIEF, DESTINY_BOND, TRICK, KNOCK_OFF, COVET = 150, 168, 194, 271, 282, 343
local BODY_SLAM = 34
local FOE, HOLDER = 1, 2 -- battlers in the foe-* cases
local SKILL_SWAP, GRUDGE = 285, 288
local ROLE_PLAY, PORYGON = 272, 137
local STENCH, STICKY_HOLD, PICKUP, TRACE = 1, 60, 53, 36
local STATUS3_TRACE, ABILITYEFFECT_TRACE = 1 << 20, 11
local ELECTRODE, BRICK_BREAK, SHADOW_PUNCH = 101, 280, 325
local MON_DATA_PP1 = 17
local NUGGET, PEARL = 110, 106
local FLAG_SYS_POKEMON_GET = 0x828
local TRAINER_BEN, TRAINER_TWINS, TRAINER_SIZE = 89, 484, 0x28
local TRAINER_MON_SIZE = 16 -- struct TrainerMonItemCustomMoves
local SECRET_BASE = 0x400
local MOVE_EFFECT_STEAL_ITEM = 31
local BATTLE_TYPE_LINK = 1 << 1
-- Offsets in the guarded script: pause, printstring and waitmessage are three
-- bytes each, then the 14-byte jumpifword, then tryfaintmon.
local LINK_CHECK, FAINT_STEP = 9, 23
local BATTLE_MON_SIZE = 0x58
local SPRITE_SIZE, MAX_SPRITES = 0x44, 64
local SPECIES_INFO_SIZE, ABILITIES = 0x1C, 0x16
local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

local function case(t)
    local c = {move = THIEF, ability = STICKY_HOLD, level = 10, item = NUGGET, held = 0, foes = 2}
    for k, v in pairs(t) do c[k] = v end
    return c
end

local SCENARIOS = {
    ["thief-ko"] = case {reshow = true},
    ["covet-ko"] = case {move = COVET, reshow = true},
    ["thief-survive"] = case {level = 100, survive = true},
    ["covet-survive"] = case {level = 100, survive = true, move = COVET},
    ["thief-ko-plain"] = case {ability = STENCH},
    ["covet-ko-plain"] = case {ability = STENCH, move = COVET},
    ["thief-survive-plain"] = case {ability = STENCH, level = 100, survive = true},
    ["thief-ko-noitem"] = case {item = 0},
    ["thief-ko-fullhands"] = case {held = PEARL},
    ["thief-ko-last"] = case {foes = 1},
    ["covet-ko-last"] = case {foes = 1, move = COVET},
    ["thief-ko-animsoff"] = case {animsOff = true},
    ["thief-ko-double"] = case {double = true, foes = 3},
    ["thief-ko-double-plain"] = case {double = true, foes = 3, ability = STENCH},
    ["thief-ko-dbond"] = case {dbond = true},
    ["thief-ko-dbond-plain"] = case {dbond = true, ability = STENCH},
    ["enemy-thief-ko"] = case {enemy = true},
    ["enemy-thief-ko-plain"] = case {enemy = true, ability = STENCH},
    -- The other two users of the Sticky Hold script, with a holder that lives.
    ["trick-sticky"] = case {move = TRICK, held = PEARL, survive = true},
    ["knockoff-sticky"] = case {move = KNOCK_OFF, level = 100, survive = true},
}
-- Two-turn cases. "setup" is the move slot Meowth uses first, "third" its third
-- move and "finisher" the slot it attacks with after the knockout.
for name, move in pairs({["thief"] = THIEF, ["covet"] = COVET}) do
    local grudge = {move = move, record = true, setup = 1, third = BODY_SLAM, finisher = 2}
    local swap = {move = move, record = true, ability = STENCH, meowthAbility = STICKY_HOLD, third = SKILL_SWAP}
    local function with(base, extra)
        local t = {}
        for k, v in pairs(base) do t[k] = v end
        for k, v in pairs(extra) do t[k] = v end
        return case(t)
    end
    SCENARIOS[name .. "-ko-grudge"] = with(grudge, {foeMove = GRUDGE})
    SCENARIOS[name .. "-ko-nogrudge"] = with(grudge, {foeMove = SPLASH})
    SCENARIOS[name .. "-ko-swap"] = with(swap, {setup = 2})
    SCENARIOS[name .. "-ko-noswap"] = with(swap, {setup = 1})
end
-- Double battles where a foe steals from the player's holder. "mate" is the
-- teammate, "mateSlot"/"mateTarget" its move and "holderMove" the holder's.
for name, move in pairs({["thief"] = THIEF, ["covet"] = COVET}) do
    local function foe(extra)
        local t = {move = move, foeDouble = true, double = true, level = 50}
        for k, v in pairs(extra) do t[k] = v end
        return case(t)
    end
    -- The move menu cannot reach past an empty slot, so there are no gaps.
    local snorlax = {SNORLAX, {SPLASH, BODY_SLAM}}
    local meowth = {MEOWTH, {SPLASH, SKILL_SWAP, BODY_SLAM}}
    local holderMoves = {SPLASH, GRUDGE}
    SCENARIOS["foe-" .. name .. "-ko-grudge"] = foe {mate = snorlax, mateSlot = 0, finisher = 1,
                                                     holderMoves = holderMoves, holderMove = 1}
    SCENARIOS["foe-" .. name .. "-ko-nogrudge"] = foe {mate = snorlax, mateSlot = 0, finisher = 1,
                                                       holderMoves = holderMoves, holderMove = 0}
    local swapping = {mate = meowth, finisher = 2, holderMoves = {SPLASH}, holderMove = 0, ability = STENCH,
                      meowthAbility = STICKY_HOLD}
    local function with(extra)
        for k, v in pairs(swapping) do extra[k] = v end
        return foe(extra)
    end
    SCENARIOS["foe-" .. name .. "-ko-swap"] = with {mateSlot = 1, mateTarget = HOLDER}
    SCENARIOS["foe-" .. name .. "-ko-noswap"] = with {mateSlot = 0}
end
-- Cases where the foe's holder gains its Ability from Meowth.
for name, move in pairs({["thief"] = THIEF, ["covet"] = COVET}) do
    for suffix, donor in pairs({[""] = STICKY_HOLD, ["-plain"] = false}) do
        SCENARIOS[name .. "-ko-roleplay" .. suffix] = case {move = move, gain = "roleplay", ability = STENCH,
            meowthAbility = donor or nil, foeMove = ROLE_PLAY, setup = 1, third = BODY_SLAM, finisher = 2}
        SCENARIOS[name .. "-ko-trace" .. suffix] = case {move = move, gain = "trace", ability = STENCH,
            meowthAbility = donor or nil, holderSpecies = PORYGON}
    end
end
-- The player's holder copies from the foe's Meowth, which then steals from it.
for name, move in pairs({["thief"] = THIEF, ["covet"] = COVET}) do
    for suffix, donor in pairs({[""] = STICKY_HOLD, ["-plain"] = false}) do
        SCENARIOS["enemy-" .. name .. "-ko-roleplay" .. suffix] = case {move = move, enemy = true,
            gain = "roleplay", ability = STENCH, meowthAbility = donor or nil, level = 50, foeLevel = 5,
            holderHp = 1, holderMoves = {SPLASH, ROLE_PLAY}, holderSlotUsed = 1}
        SCENARIOS["enemy-" .. name .. "-ko-trace" .. suffix] = case {move = move, enemy = true,
            gain = "trace", ability = STENCH, meowthAbility = donor or nil, holderSpecies = PORYGON}
    end
end
-- Cases where the Trace holder comes in after play has started. "third" is the
-- move Meowth opens with, against "lead".
for name, move in pairs({["thief"] = THIEF, ["covet"] = COVET}) do
    for suffix, donor in pairs({[""] = STICKY_HOLD, ["-plain"] = false}) do
        for route, open in pairs({switch = {{ELECTRODE, 40, 0, SPLASH}, SHADOW_PUNCH},
                                  replace = {{RATTATA, 5, 0, SPLASH}, BODY_SLAM}}) do
            SCENARIOS[name .. "-ko-trace-" .. route .. suffix] = case {move = move, gain = "trace",
                route = route, ability = STENCH, meowthAbility = donor or nil, holderSpecies = PORYGON,
                foeMove = BRICK_BREAK, lead = open[1], setup = 2, third = open[2], finisher = 2}
        end
    end
end
local linked = CFG.scenario:sub(1, 5) == "link-"
local scenario = assert(SCENARIOS[linked and CFG.scenario:sub(6) or CFG.scenario], "unknown scenario")
local holderSlot = scenario.foeDouble and HOLDER or scenario.enemy and 0 or 1
local holderSpecies = scenario.holderSpecies or GRIMER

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
-- State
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

local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end
local function hp(battler) return emu:read16(mon(battler, 0x28)) end

local function logState(tag)
    local fields = {}
    for battler = 0, 3 do
        fields[#fields + 1] = string.format("%d,%d,%d,%d", hp(battler), emu:read16(mon(battler, 0x2E)),
                                            emu:read8(mon(battler, 0x20)), emu:read16(mon(battler, 0)))
    end
    log("state", tag, table.unpack(fields))
end

local function logPP(tag, battler, kind)
    local fields = {}
    for slot = 0, 3 do
        fields[#fields + 1] = string.format("%d,%d", emu:read16(mon(battler or 0, 0x0C + 2 * slot)),
                                            emu:read8(mon(battler or 0, 0x24 + slot)))
    end
    log(kind or "pp", tag, table.unpack(fields))
end

-- Battle Pokemon sprites that are on screen: the ones built from the shared
-- multiuse template. The palette number is the battler that owns the graphics.
local function monSprites()
    local found = {}
    for id = 0, MAX_SPRITES - 1 do
        local at = S.gSprites + SPRITE_SIZE * id
        local flags = emu:read8(at + 0x3E)
        if flags & 1 == 1 and flags & 4 == 0 and emu:read32(at + 0x14) == S.gMultiuseSpriteTemplate then
            local x = emu:read16(at + 0x20) + emu:read16(at + 0x24)
            local y = emu:read16(at + 0x22) + emu:read16(at + 0x26)
            x, y = x & 0xFFFF, y & 0xFFFF
            if x < 240 and y < 160 then
                found[#found + 1] = {id = id, battler = emu:read16(at + 4) >> 12,
                                     species = emu:read16(at + 0x32), x = x, y = y}
            end
        end
    end
    return found
end

local holderSprite -- {id, species} as drawn before the move

local function logSprites(tag)
    local list, stillDrawn = {}, 0
    for _, s in ipairs(monSprites()) do
        list[#list + 1] = string.format("%d:%d:%d:%d:%d", s.id, s.battler, s.species, s.x, s.y)
        if holderSprite and s.id == holderSprite.id and s.battler == holderSlot
           and s.species == holderSprite.species then
            stillDrawn = 1
        end
    end
    local owned = {}
    for battler = 0, scenario.double and 3 or 1 do
        owned[#owned + 1] = emu:read8(S.gBattlerSpriteIds + battler)
    end
    log("sprites", tag, stillDrawn, table.concat(list, " "), table.concat(owned, ","))
end

-- Checkpoints taken a little after a message appears.
local pending = {}
local battleStarted, lastMessage, seen = false, "", {}
local armed, savedOpponent, guardSeen, hitSeen, copySeen = false, nil, false, false, false
local function watch()
    if battleStarted and isCb2("BattleMainCB2") then
        local text = message()
        if text ~= lastMessage then
            lastMessage = text
            log("msg", text)
            for tag, pattern in pairs({sticky = "STICKY HOLD made", stole = "stole", fainted = "fainted",
                                       exp = "EXP%. Point", trainer = "for winning"}) do
                -- A lead that faints first must not stand in for the holder.
                if text:find(pattern) and not seen[tag] and not (scenario.route and not hitSeen) then
                    seen[tag] = true
                    -- The defeated trainer is still on screen for the prize money.
                    pending[#pending + 1] = {tag = tag, frames = tag == "trainer" and 40 or 100}
                end
            end
        end
    end
    for i = #pending, 1, -1 do
        local p = pending[i]
        p.frames = p.frames - 1
        if p.frames == 0 then
            table.remove(pending, i)
            if isCb2("BattleMainCB2") then
                logSprites(p.tag)
                logState(p.tag)
                shot(p.tag)
            end
        end
    end
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function within(address, range) return address >= range[1] and address < range[2] end
local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local function setBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local caller = emu:readRegister("lr") & ~1
        if within(caller, CFG.sites.Cmd_critcalc) then force(1) end -- no critical hit
        if within(caller, CFG.sites.Cmd_adjustnormaldamage) then force(0) end -- full damage
        if within(caller, CFG.sites.Cmd_accuracycheck) then force(0) end -- hit
        if not (scenario.foeDouble or scenario.gain) then return end
        -- The AI's one-in-two roll to switch out of a move its bench is immune to.
        if scenario.route == "switch" and within(caller, CFG.sites.FindMonWithFlagsAndSuperEffective) then
            force(0)
        end
        -- The foe's AI: target Random() & 2, then its choice among best moves.
        if scenario.foeDouble then
            if within(caller, CFG.sites.BattleAI_SetupAIData) then force(HOLDER) end
            if within(caller, CFG.sites.BattleAI_ChooseMoveOrAction) then force(1) end
        end
        local attacker = scenario.foeDouble and FOE or 1 - holderSlot
        if armed and not hitSeen and within(caller, CFG.sites.Cmd_accuracycheck)
           and emu:read8(S.gBattlerAttacker) == attacker and emu:read16(S.gCurrentMove) == scenario.move then
            hitSeen = true
            local target = emu:read8(S.gBattlerTarget)
            log("hit", attacker, target, emu:read16(S.gCurrentMove), emu:read8(S.gCurrMovePos),
                emu:read32(S.gStatuses3 + 4 * target), emu:read32(S.gBattleTypeFlags))
            logState("hit")
            if scenario.foeDouble then logPP("hit", FOE, "foepp") end
        end
    end, S.Random)

    -- Role Play and Trace, read as each is about to copy an Ability.
    local function logCopy(holder, donor)
        copySeen = true
        log("copy", scenario.gain, holder, donor, emu:read8(mon(holder, 0x20)), emu:read8(mon(donor, 0x20)),
            emu:read16(mon(holder, 0x2E)))
    end
    if scenario.gain == "roleplay" then
        emu:setBreakpoint(function()
            if battleStarted and not copySeen then
                logCopy(emu:read8(S.gBattlerAttacker), emu:read8(S.gBattlerTarget))
            end
        end, S.Cmd_trycopyability)
    elseif scenario.gain == "trace" then
        emu:setBreakpoint(function()
            if copySeen or not battleStarted or emu:readRegister("r0") & 0xFF ~= ABILITYEFFECT_TRACE then return end
            if emu:read32(S.gStatuses3 + 4 * holderSlot) & STATUS3_TRACE == 0 then return end
            logCopy(holderSlot, 1 - holderSlot) -- the only opposing battler
            logState("entry")
            if scenario.route then -- the holder's picture exists only now
                holderSprite = {id = emu:read8(S.gBattlerSpriteIds + holderSlot),
                                species = emu:read16(mon(holderSlot, 0))}
                logSprites("entry")
                shot("entry")
            end
        end, S.AbilityBattleEffects)
    end

    -- A foe's switch or replacement: who left, read before the new data is
    -- copied in, and who arrived, read as the switch-in effects start.
    if scenario.route then
        local leaving
        emu:setBreakpoint(function()
            if battleStarted then leaving = {emu:read16(mon(holderSlot, 0)), hp(holderSlot)} end
        end, S.Cmd_switchindataupdate)
        emu:setBreakpoint(function()
            if not leaving then return end
            local at = emu:read32(S.gBattlescriptCurrInstr)
            local how = "other"
            if at >= S.BattleScript_DoSwitchOut and at < S.BattleScript_PursuitDmgOnSwitchOut then
                how = "switch"
            elseif at >= S.BattleScript_FaintedMonSendOutNew and at < S.BattleScript_FaintedMonEnd then
                how = "replace"
            end
            log("switchin", how, holderSlot, leaving[1], leaving[2], emu:read16(mon(holderSlot, 0)),
                emu:read8(mon(holderSlot, 0x20)))
            leaving = nil
        end, S.Cmd_switchineffects)
    end

    emu:setBreakpoint(function()
        if (scenario.enemy or scenario.foeDouble) and armed and not savedOpponent
           and emu:read8(S.gBattleCommunication + 3) == MOVE_EFFECT_STEAL_ITEM then
            savedOpponent = emu:read16(S.gTrainerBattleOpponent_A)
            emu:write16(S.gTrainerBattleOpponent_A, SECRET_BASE)
            log("secretbase", savedOpponent, emu:read16(S.gTrainerBattleOpponent_A),
                emu:read32(S.gBattleTypeFlags))
        end
    end, S.SetMoveEffect)

    -- Read as soon as the move's script has ended, before fainted battlers are
    -- handled and replaced.
    emu:setBreakpoint(function()
        if not (armed and (hp(holderSlot) < scenario.startHp or seen.sticky)) then return end
        -- startHp is the lead's; wait until the holder itself has been hit.
        if scenario.route and not hitSeen then return end
        armed = false
        if savedOpponent then
            emu:write16(S.gTrainerBattleOpponent_A, savedOpponent)
            savedOpponent = nil
            log("restored", emu:read16(S.gTrainerBattleOpponent_A))
        end
        log("after", hp(0), hp(1), hp(2), hp(3))
        logState("after")
        if scenario.record then logPP("after") end
        if scenario.foeDouble then logPP("after", FOE, "foepp") end
    end, S.HandleFaintedMonActions)

    -- The player's forced replacement rebuilds the battle screen, so the
    -- pictures are read just before the party screen opens.
    local replacing = false
    emu:setBreakpoint(function()
        if scenario.enemy and not replacing and hp(holderSlot) == 0 then
            replacing = true
            logSprites("replace")
            shot("replace")
        end
    end, S.Cmd_openpartyscreen)

    -- The link check. A second breakpoint at the command's return address
    -- restores the flags before anything else can read them.
    local check, returnSet = nil, false
    local function returned()
        if not check then return end
        local nextInstruction = emu:read32(S.gBattlescriptCurrInstr)
        local during = emu:read32(S.gBattleTypeFlags)
        emu:write32(S.gBattleTypeFlags, check)
        log("guard", during, nextInstruction, emu:read32(S.gBattleTypeFlags), check)
        check, guardSeen = nil, true
    end
    emu:setBreakpoint(function()
        if emu:read32(S.gBattlescriptCurrInstr) ~= S.BattleScript_StickyHoldActivates + LINK_CHECK then return end
        check = emu:read32(S.gBattleTypeFlags)
        if linked then emu:write32(S.gBattleTypeFlags, check | BATTLE_TYPE_LINK) end
        if not returnSet then
            returnSet = true
            emu:setBreakpoint(returned, emu:readRegister("lr") & ~1)
        end
    end, S.Cmd_jumpifword)

    emu:setBreakpoint(function()
        if guardSeen and emu:read32(S.gBattlescriptCurrInstr) == S.BattleScript_StickyHoldActivates + FAINT_STEP then
            log("faintstep", emu:read32(S.gBattleTypeFlags))
        end
    end, S.Cmd_tryfaintmon)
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

local function patchRom(address, value)
    emu.memory.cart0:write8(address - 0x08000000, value)
    assert(emu:read8(address) == value, "ROM patch did not take")
end

local function patchSpecies()
    local at = S.gSpeciesInfo + SPECIES_INFO_SIZE * GRIMER + ABILITIES
    assert(emu:read8(at) == STENCH and emu:read8(at + 1) == STICKY_HOLD, "unexpected Grimer Abilities")
    patchRom(at, scenario.ability)
    patchRom(at + 1, scenario.ability)
    if scenario.meowthAbility then
        at = S.gSpeciesInfo + SPECIES_INFO_SIZE * MEOWTH + ABILITIES
        assert(emu:read8(at) == PICKUP and emu:read8(at + 1) == 0, "unexpected Meowth Abilities")
        patchRom(at, scenario.meowthAbility)
        patchRom(at + 1, scenario.meowthAbility)
    end
    if scenario.holderSpecies then -- left as it is
        at = S.gSpeciesInfo + SPECIES_INFO_SIZE * scenario.holderSpecies + ABILITIES
        assert(emu:read8(at) == TRACE and emu:read8(at + 1) == 0, "unexpected Porygon Abilities")
    end
end

local FOE_HOLDER_PARTY -- {species, level, item, move in all four slots}
local function foeParty()
    if scenario.foeDouble then
        return {{RATTATA, 5, 0, {SPLASH, scenario.move}}, {PIDGEY, 5, 0, SPLASH}}
    end
    if scenario.enemy then
        -- A copy case gives Meowth the theft move alone.
        local theft = scenario.gain and {scenario.move} or scenario.move
        return {{MEOWTH, scenario.foeLevel or 50, 0, theft}, {RATTATA, 5, 0, SPLASH}}
    end
    local holder = {holderSpecies, scenario.level, scenario.item,
                    scenario.foeMove or (scenario.dbond and DESTINY_BOND or SPLASH)}
    if scenario.double then
        return {holder, {RATTATA, 5, 0, SPLASH}, {RATTATA, 5, 0, SPLASH}}
    end
    if scenario.route == "switch" then return {scenario.lead, holder} end
    if scenario.route == "replace" then return {scenario.lead, holder, {RATTATA, 5, 0, SPLASH}} end
    local party = {holder, {RATTATA, 5, 0, SPLASH}}
    party[scenario.foes + 1] = nil
    return party
end

local function patchTrainer()
    local members = foeParty()
    for i, member in ipairs(members) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, member[2])
        emu:write16(at + 4, member[1])
        emu:write16(at + 6, member[3])
        -- One move for all four slots, or a list of them.
        for move = 0, 3 do
            local id = member[4]
            if type(id) == "table" then id = id[move + 1] or 0 end
            emu:write16(at + 8 + 2 * move, id)
        end
    end
    local id = scenario.double and TRAINER_TWINS or TRAINER_BEN
    local entry = S.gTrainers + TRAINER_SIZE * id
    assert(emu:read8(entry + 0x18) == (scenario.double and 1 or 0), "wrong trainer format")
    patchRom(entry, 3) -- custom moves and held items
    patchRom(entry + 0x20, #members)
    for i = 0, 3 do patchRom(entry + 0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
    emu:write16(S.gTrainerBattleOpponent_A, id)
end

local function playerParty()
    if scenario.foeDouble then
        return {{scenario.mate[1], 50, 0, scenario.mate[2]}, {GRIMER, scenario.level, scenario.item, scenario.holderMoves}}
    end
    if scenario.enemy then
        return {{holderSpecies, scenario.level, scenario.item, scenario.holderMoves or {SPLASH, 0}},
                {SNORLAX, 40, 0, {SPLASH, BODY_SLAM}}}
    end
    local meowth = {MEOWTH, 50, scenario.held, {scenario.move, SPLASH, scenario.third}}
    if scenario.double then return {meowth, {SNORLAX, 40, 0, {SPLASH, 0}}} end
    return {meowth, {PIDGEY, 40, 0, {THIEF, SPLASH}}}
end

local function startBattle()
    -- Set mode, so no "change Pokemon?" prompt follows a knockout.
    local options = emu:read32(S.gSaveBlock2Ptr) + 0x14
    local bits = emu:read16(options) | (1 << 9)
    if scenario.animsOff then bits = bits | (1 << 10) end
    emu:write16(options, bits)

    patchSpecies()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    log("flagset", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    local party = playerParty()
    for _, member in ipairs(party) do call("ScriptGiveMon", member[1], member[2], member[3]) end
    for slot, member in ipairs(party) do
        for i = 1, 4 do
            call("SetMonMoveSlot", S.gPlayerParty + (slot - 1) * 100, member[4][i] or 0, i - 1)
        end
    end
    -- Current HP of the second party Pokemon, so any hit knocks the holder out.
    if scenario.foeDouble then emu:write16(S.gPlayerParty + 100 + 86, 1) end
    if scenario.holderHp then emu:write16(S.gPlayerParty + 86, scenario.holderHp) end
    patchTrainer()
    emu:write32(S.gRngValue, BATTLE_SEED)
    battleStarted = true
    call("StartTrainerBattle")
    waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
end

---------------------------------------------------------------------------
-- Play, through the ordinary menus
---------------------------------------------------------------------------
local function controller(battler, name)
    return emu:read32(S.gBattlerControllerFuncs + 4 * battler) == S[name] + 1
end

local function awaitingAction(battler)
    return isCb2("BattleMainCB2") and controller(battler, "HandleInputChooseAction")
end

local partyPicks = 0
-- Run the battle on until the player is asked to act or the field is back. B
-- advances messages; the party screen after a faint takes the second Pokemon.
local function advance()
    for _ = 1, 200 do
        local inParty = 0
        for _ = 1, 90 do
            if awaitingAction(0) or (scenario.double and awaitingAction(2)) then wait(40) return "menu" end
            if isCb2("CB2_Overworld") then return "field" end
            if isCb2("CB2_UpdatePartyMenu") then
                inParty = inParty + 1
                if inParty == 60 then
                    shot("party-screen")
                    partyPicks = partyPicks + 1
                    assert(partyPicks <= 3, "stuck on the party screen")
                    press(DOWN) press(A, 40) press(A, 60)
                    break
                end
            end
            coroutine.yield()
        end
        if isCb2("BattleMainCB2") then press(B, 1) end
    end
    shot("stuck")
    error("battle stopped advancing; last message: " .. lastMessage)
end

local function chooseMove(battler, slot, target)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    if slot == 1 then press(RIGHT) end
    if slot == 2 then press(DOWN) end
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

-- One whole turn. "slot" is the move slot for battler 0.
local function turn(slot, target)
    chooseMove(0, slot, scenario.double and slot == 0 and target or nil)
    if scenario.double then
        waitFor("partner's menu", 900, function() return awaitingAction(2) end)
        wait(40)
        chooseMove(2, 0)
    end
    wait(30)
end

local function checkpoint(tag)
    logSprites(tag)
    logState(tag)
    shot(tag)
end

local function finish()
    wait(180)
    shot("field")
    local function get(slot, field) return call("GetMonData3", S.gPlayerParty + slot * 100, field, 0) end
    if scenario.record then
        for move = 0, 2 do
            log("end", string.format("party0_pp%d=%d", move + 1, get(0, MON_DATA_PP1 + move)))
        end
    end
    for slot = 0, 1 do
        log("end", string.format("party%d_item=%d", slot, get(slot, 12)))
        log("end", string.format("party%d_exp=%d", slot, get(slot, 25)))
        log("end", string.format("party%d_friendship=%d", slot, get(slot, 32)))
        log("end", string.format("party%d_hp=%d", slot, get(slot, 57)))
    end
    log("end", "outcome=" .. emu:read8(S.gBattleOutcome))
    log("end", "playerFaints=" .. emu:read8(S.gBattleResults))
    log("end", "foeFaints=" .. emu:read8(S.gBattleResults + 1))
end

local function play()
    assert(advance() == "menu", "no first menu")
    if not scenario.route then
        holderSprite = {id = emu:read8(S.gBattlerSpriteIds + holderSlot),
                        species = emu:read16(mon(holderSlot, 0))}
        assert(holderSprite.species == holderSpecies, "holder is not in place")
    end
    checkpoint("before")
    if scenario.foeDouble then logPP("before", FOE, "foepp") end
    scenario.startHp = hp(holderSlot)
    if scenario.dbond then
        turn(1) -- Splash while the foe sets Destiny Bond
        assert(advance() == "menu", "no second menu")
    end
    if scenario.setup then
        if scenario.record then logPP("before") end
        turn(scenario.setup)
        assert(advance() == "menu", "no menu after the setup turn")
        logState("setup")
        if scenario.record then
            logPP("setup")
            if scenario.foeMove then log("grudge", emu:read32(S.gStatuses3 + 4 * holderSlot)) end
        end
    end
    armed = true
    if scenario.foeDouble then
        chooseMove(0, scenario.mateSlot, scenario.mateTarget)
        waitFor("holder's menu", 900, function() return awaitingAction(HOLDER) end)
        wait(40)
        chooseMove(HOLDER, scenario.holderMove)
        wait(30)
    else
        turn(scenario.holderSlotUsed or 0, 1)
    end
    local where = advance()
    if where == "menu" then checkpoint("next") end
    if scenario.reshow then
        -- Look at the party and come back, which rebuilds the battle screen.
        press(LEFT) press(UP) press(DOWN) press(A, 10)
        waitFor("party screen", 600, function() return isCb2("CB2_UpdatePartyMenu") end)
        wait(60)
        press(B, 60)
        assert(advance() == "menu", "no menu after the party screen")
        checkpoint("reshow")
    end
    if scenario.survive then
        log("done-turn", where)
        return
    end
    -- Play the battle out to check that the field draws normally afterwards.
    for _ = 1, 8 do
        if where == "field" then break end
        if scenario.foeDouble then
            -- Only the teammate is left: Body Slam, one foe at a time.
            -- With one foe left the game asks for no target.
            chooseMove(0, scenario.finisher, hp(1) > 0 and hp(3) > 0 and 1 or nil)
            wait(30)
        elseif scenario.enemy then
            turn(1) -- the replacement attacks
        elseif scenario.double then
            turn(0, hp(1) > 0 and 1 or 3)
        else
            -- Meowth's move, or Pidgey's Thief after a Destiny Bond. Grudge
            -- leaves the first slot empty, so those cases use the third.
            turn(scenario.finisher or 0)
        end
        where = advance()
    end
    assert(where == "field", "battle did not end")
    finish()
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
    watch()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
