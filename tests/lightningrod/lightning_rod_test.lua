-- Lightning Rod vacant slot, autorun inside mGBA 0.11. run.py prepends a CFG
-- table (the case, symbols, stub bytes, roll sites, log and screenshot folder).
--
-- Fixture: a new game, two player Pokemon and the Twins double battle. The
-- Twins' table entry is patched in the emulator's copy of the ROM to read a two
-- Pokemon party from EWRAM. party[1] is battler 1 (opposing left) and party[2]
-- is battler 3 (opposing right). Battlers 0 and 2 are the player's two.
-- Rhyhorn is the Lightning Rod holder; SETUP_SEED gives the player's Rhyhorn
-- that Ability, and double battle trainers always get the first one.
--
-- Player side holder (the vacant slot retail can leave stale):
--   turn 1  Starmie knocks out the foe that shares the holder's party index.
--           (Cases named "cleared-*" skip this.)
--   turn 2  Starmie knocks out its own partner, the holder, with Water Gun.
--           The player has no replacement. The other foe attacks.
-- Opposing side holder ("foe-*"): Starmie knocks out the foe holder and Rattata
-- attacks in the same turn.
--
-- Leftover cases: the holder has another Ability and a held Charcoal, and is on
-- the left. Turns 1 and 2 are as above, with Ice Beam. Turn 3 is the probe (see
-- LEFTOVERS). "trap" plays a fourth turn, when the foe's AI may switch.
-- "*-cleared" skips the knockout in turn 1, so nothing is left behind.
--
-- Only setup (new game, party, battle start) calls game functions. The knockouts
-- are chosen from the battle menus, and the foes use their own AI controller.
-- Chance rolls are decided by writing gRngValue as Random() is entered from a
-- named function, for the whole battle:
--   BattleAI_SetupAIData  the foe's target          cfg.aim
--   Cmd_metronome         the move                  Thunderbolt
--   GetMoveTarget         Metronome's random target cfg.pick
--   Cmd_critcalc 1 (none), damage rolls 0 (full), accuracy 0 (hit),
--   Cmd_seteffectwithchance 99 (no paralysis)
--   ShouldSwitchIfNaturalCure 1 (the sleeping foe wants to switch)
--
-- Records, one per line. "phase" is 1 while the recorded Electric move runs,
-- 2 for the rest of that turn and 3 during the extra turn after it.
--   msg|phase|text                              each new battle message
--   rand|phase|return address|forced            each Random() call made by game logic
--   slots|tag|hp|ability|absent|species (x4)    battlers 0 to 3
--   chosen|target|move|link flag                the choice as the move starts
--   gate|site|link flag|battler                 a point where a redirect is decided
--   cancel|move|target|link flag                each Cmd_attackcanceler
--   before|hp0|hp1|hp2|hp3                      as the move starts
--   after|hp0|hp1|hp2|hp3                       as the move finishes
--   menu|hp0|hp1|hp2|hp3                        each turn the player is asked to act
--   continued                                   one more whole turn was played
--   items|item0|item1|item2|item3               held items at each menu
--   pp|battler 0's four|1's|2's|3's             PP at each menu
--   faint|link flag                             a link case's flag as a faint is handled
--
-- Foe slot collision ("collision-*"): the only route source inspection found on
-- which the game itself marks a foe party index and later faints it again. The
-- fixture's double battle trainer has four Pokemon, which no retail double
-- battle trainer has, so these cases are not a natural reproduction. After the
-- fixture is built nothing writes battle state; the moves come from the menus
-- and the foes' own AI. Foe party index 0 Rhyhorn, 1 Rattata, 2 Shedinja,
-- 3 Snorlax.
--   turn 1  Roar brings Snorlax (the Roar roll is forced) into battler 1.
--   turn 2  Perish Song. The players' Exploud have Soundproof.
--   turn 3  Spikes on the foe side ("collision-cleared-*": Splash instead).
--   turn 5  Both foes switch. Battler 1 picks Shedinja and battler 3 picks
--           Rhyhorn. Shedinja faints to Spikes, and battler 1's replacement
--           takes the Rhyhorn that battler 3 is still waiting to send out.
--   turns 6 and 7  the other battler is knocked out twice, which empties the bench.
--   turn 8  the battler under test is knocked out with no replacement.
--   turn 9  Thunderbolt at the living foe.
-- "collision-live-*" keeps the second Rhyhorn alive and probes on turn 8.
--
-- followup.py sets CFG.follow and adds scenarios (right slot mirrors, Magnet
-- Pull, Arena Trap, Cloud Nine, Minus, revival, foe faint paths, injected foe
-- slot checks). With CFG.follow each menu also records:
--   party|slot|species|item|abilityNum|hp|maxHP|personality   player party 1-3
--   index|i0|i1|i2|i3                           gBattlerPartyIndexes
--   ids|p0|p1|p2|p3                             personality held by each battler slot
--   flags|absent byte|givenExpMons
-- and as they happen:
--   getexp|battler|ability|item|givenExpMons    Cmd_getexp, on each change
--   write|battler|pc|ability                    a write to a slot's Ability byte
--   act|attacker|move|target                    every Cmd_attackcanceler
--   lookup|caseID|ability|return address        AbilityBattleEffects, watched Ability
--   inject|old|new                              givenExpMons set by the fixture
--   asked|battler                               the move menu was opened for it
--   revived|battler                             Revive was used from the Bag
--   switchmsg|text  or  switched|battler        result of a switch attempt
-- Collision cases also record, at each menu and as they happen:
--   foes|hp (x6)                                foe party HP by party index
--   pick|battler|chosen|i1|i3|pending1|pending3 a foe AI's switch choice, with the
--                                               party index of battlers 1 and 3
--                                               and their pending switches
--   expmark|battler|party index|givenExpMons    Cmd_getexp, on each change
--   faintcheck|battler|party index|givenExpMons a fainted, not yet absent slot

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local PIDGEY, RATTATA, RHYHORN, STARMIE, SNORLAX = 16, 19, 111, 121, 143
local TACKLE, WATER_GUN, THUNDERBOLT, METRONOME, SPLASH = 33, 55, 85, 118, 150
local HELPING_HAND = 270
local FLAG_SYS_POKEMON_GET = 0x828
local TRAINER_TWINS_ELI_ANNE, TRAINER_SIZE = 484, 0x28
local TRAINER_MON_SIZE = 16 -- agbcc pads struct TrainerMonNoItemCustomMoves
local CHANSEY, WOBBUFFET, PLUSLE, MINUN, ABSOL, RAYQUAZA = 113, 202, 353, 354, 376, 406
local ICE_BEAM, EARTHQUAKE, SWIFT, SPORE, RAIN_DANCE = 58, 89, 129, 147, 240
local ITEM_CHARCOAL = 215
local PP, ITEM = 0x24, 0x2E
local BATTLE_TYPE_LINK = 1 << 1
local BATTLE_MON_SIZE, ABILITY, HP = 0x58, 0x20, 0x28
local BATTLE_MON_PERSONALITY = 0x48
local DIGLETT, PSYDUCK, MAGNEMITE, VAPOREON, SKARMORY, SHEDINJA = 50, 54, 81, 134, 227, 303
local SELF_DESTRUCT, SPIKES, SANDSTORM = 120, 191, 201
local ITEM_REVIVE, MON_DATA_ABILITY_NUM, GIVEN_EXP = 24, 46, 0xDF
local ABILITY_CLOUD_NINE, ABILITY_MAGNET_PULL, ABILITY_MINUS, ABILITY_ARENA_TRAP = 13, 42, 58, 71
local MOVE_TARGET = 0x0C -- moveTarget in BattleStruct
local EXPLOUD = 372
local ROAR, FLAMETHROWER, NIGHT_SHADE, LEECH_LIFE, PERISH_SONG = 46, 53, 101, 141, 195
local MON_TO_SWITCH = 0x5C -- monToSwitchIntoId in BattleStruct

local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

local SPLASH_CHOICE = {slot = 1}

-- A case with the holder on the player's side. "slot" is the holder's battler:
-- 0 (left) or 2 (right). The foe sharing its party index is knocked out first,
-- and the other one uses "move" at Starmie.
local function ally(slot, extra)
    local c = {slot = slot, move = THUNDERBOLT, holder = RHYHORN, collide = true, ko = true}
    for k, v in pairs(extra or {}) do c[k] = v end
    c.survivor = 2 - c.slot
    c.fodder = c.slot + 1
    c.user = 3 - c.slot
    c.aim = c.aim == "holder" and c.slot or c.survivor
    return c
end

-- A case with the holder on the opposing side: 1 (left) or 3 (right).
local function foe(slot, extra)
    local c = {slot = slot, move = THUNDERBOLT, holder = RHYHORN, ko = true, foeSide = true}
    for k, v in pairs(extra or {}) do c[k] = v end
    c.survivor = 4 - c.slot
    c.user = 2
    c.aim = 0
    return c
end

local LINK, METRO = {link = true}, {move = METRONOME}
local SCENARIOS = {
    ["vacant-left"] = ally(0),
    ["vacant-right"] = ally(2),
    ["later-left"] = ally(0, {later = true}),
    ["later-right"] = ally(2, {later = true}),
    ["metronome-left"] = ally(0, METRO),
    ["metronome-right"] = ally(2, METRO),
    ["chosen-vacant"] = ally(0, {aim = "holder"}),
    ["tackle-left"] = ally(0, {move = TACKLE}),
    ["plain-left"] = ally(0, {holder = RATTATA}),
    ["plain-right"] = ally(2, {holder = RATTATA}),
    ["cleared-left"] = ally(0, {collide = false}),
    ["cleared-right"] = ally(2, {collide = false}),
    ["living-left"] = ally(0, {ko = false}),
    ["living-right"] = ally(2, {ko = false}),
    ["living-metronome"] = ally(0, {ko = false, move = METRONOME}),
    ["foe-vacant-left"] = foe(1),
    ["foe-vacant-right"] = foe(3),
    ["foe-living-left"] = foe(1, {ko = false}),
    -- The battle is flagged as a link battle while the target is decided.
    ["link-left"] = ally(0, LINK),
    ["link-right"] = ally(2, LINK),
    ["link-metronome-left"] = ally(0, {link = true, move = METRONOME}),
    ["link-metronome-right"] = ally(2, {link = true, move = METRONOME}),
    ["link-living-left"] = ally(0, {link = true, ko = false}),
}

-- The Ability left in the vacant slot, and the turn that shows its effect.
--   foeSpecies, foeLevel, move   the foe attacker
--   probe = {move, target}       Starmie's (or Minun's) move in turn 3; without
--                                one the player's survivor uses Splash
local LEFTOVERS = {
    -- Pressure: the foe's spread move costs an extra PP.
    pressure = {holder = ABSOL, move = SWIFT},
    -- Pressure: so does the player's own Earthquake.
    ["pressure-own"] = {holder = ABSOL, move = SPLASH, probe = {EARTHQUAKE}},
    -- Plus: Minun's special attack is raised.
    plus = {holder = PLUSLE, survivorSpecies = MINUN, move = SPLASH, foeSpecies = SNORLAX, foeLevel = 40,
            probe = {WATER_GUN, 3}},
    -- Air Lock: rain stops raising Water Gun's damage.
    airlock = {holder = RAYQUAZA, move = RAIN_DANCE, foeSpecies = SNORLAX, foeLevel = 40,
               probe = {WATER_GUN, 3}},
    -- Shadow Tag: the foe's AI cannot switch its sleeping Chansey out.
    trap = {holder = WOBBUFFET, move = SPLASH, foeSpecies = CHANSEY, foeLevel = 30,
            probe = {SPORE, 3}, spares = {RATTATA, RATTATA}},
    -- Magnet Pull: the foe's AI cannot switch its Steel Skarmory to the
    -- Vaporeon that would absorb the Water Gun it just took.
    -- The AI reads the move that last landed on Skarmory, and the end of
    -- Skarmory's own action clears it. Helping Hand's priority makes Skarmory
    -- act first, so the Water Gun is still recorded at the next choice.
    magnetpull = {holder = MAGNEMITE, abilityNum = 0, move = HELPING_HAND, foeSpecies = SKARMORY, foeLevel = 40,
                  probe = {WATER_GUN, 3}, spares = {RATTATA, VAPOREON}, lookup = ABILITY_MAGNET_PULL},
    -- Arena Trap: as "trap".
    arenatrap = {holder = DIGLETT, abilityNum = 1, move = SPLASH, foeSpecies = CHANSEY, foeLevel = 30,
                 probe = {SPORE, 3}, spares = {RATTATA, RATTATA}, lookup = ABILITY_ARENA_TRAP},
    -- Cloud Nine: rain stops raising Water Gun's damage (damage calculation).
    cloudnine = {holder = PSYDUCK, abilityNum = 1, move = RAIN_DANCE, foeSpecies = SNORLAX, foeLevel = 40,
                 probe = {WATER_GUN, 3}, lookup = ABILITY_CLOUD_NINE},
    -- Cloud Nine: end of turn sandstorm damage (a lookup that checks HP).
    cloudninesand = {holder = PSYDUCK, abilityNum = 1, move = SANDSTORM, foeSpecies = SNORLAX,
                     foeLevel = 40, lookup = ABILITY_CLOUD_NINE},
    -- Minus: Plusle's special attack is raised.
    minus = {holder = MINUN, abilityNum = 0, survivorSpecies = PLUSLE, move = SPLASH, foeSpecies = SNORLAX,
             foeLevel = 40, probe = {WATER_GUN, 3}, lookup = ABILITY_MINUS},
}
local NEW = {magnetpull = true, arenatrap = true, cloudnine = true, cloudninesand = true, minus = true}
for name, spec in pairs(LEFTOVERS) do
    for _, position in ipairs({{"", 0}, {"-right", 2}}) do
        local variants = {[""] = {}, ["-cleared"] = {collide = false}}
        -- A living holder, so that the Ability works as it is meant to.
        if NEW[name] then variants["-live"] = {ko = false} end
        for suffix, extra in pairs(variants) do
            local c = {leftover = true, item = ITEM_CHARCOAL}
            for k, v in pairs(spec) do c[k] = v end
            for k, v in pairs(extra) do c[k] = v end
            SCENARIOS[name .. position[1] .. suffix] = ally(position[2], c)
        end
    end
end
SCENARIOS["link-pressure"] = ally(0, {leftover = true, item = ITEM_CHARCOAL, holder = ABSOL,
                                      move = SWIFT, link = true})
SCENARIOS["link-pressure-right"] = ally(2, {leftover = true, item = ITEM_CHARCOAL, holder = ABSOL,
                                            move = SWIFT, link = true})

-- Right slot mirrors of the other Lightning Rod cases.
SCENARIOS["chosen-vacant-right"] = ally(2, {aim = "holder"})
SCENARIOS["tackle-right"] = ally(2, {move = TACKLE})
SCENARIOS["living-metronome-right"] = ally(2, {ko = false, move = METRONOME})
SCENARIOS["link-living-right"] = ally(2, {link = true, ko = false})

-- Revive the fainted partner from the Bag.
SCENARIOS["revive-left"] = ally(0, {revive = true, item = ITEM_CHARCOAL})
SCENARIOS["revive-right"] = ally(2, {revive = true, item = ITEM_CHARCOAL})
SCENARIOS["revive-cleared-left"] = ally(0, {revive = true, item = ITEM_CHARCOAL, collide = false})
SCENARIOS["revive-cleared-right"] = ally(2, {revive = true, item = ITEM_CHARCOAL, collide = false})

-- Ways a foe can faint, looking for data left in a vacant foe slot.
for suffix, slot in pairs({["-left"] = 1, ["-right"] = 3}) do
    SCENARIOS["foe-direct" .. suffix] = foe(slot, {path = "direct", item = ITEM_CHARCOAL})
    SCENARIOS["foe-after-player" .. suffix] = foe(slot, {path = "afterplayer", item = ITEM_CHARCOAL})
    -- Injected: the fixture marks the foe's party index as already given Exp.
    SCENARIOS["injected-rod" .. suffix] = foe(slot, {path = "direct", item = ITEM_CHARCOAL, inject = true})
end
SCENARIOS["foe-selfdestruct-left"] = foe(1, {path = "selfdestruct", item = ITEM_CHARCOAL})
SCENARIOS["foe-endturn-left"] = foe(1, {path = "endturn", item = ITEM_CHARCOAL, holder = SHEDINJA})
SCENARIOS["foe-spikes-left"] = foe(1, {path = "spikes", item = ITEM_CHARCOAL, holder = SHEDINJA})
SCENARIOS["injected-shadowtag-left"] = foe(1, {path = "switchprobe", item = ITEM_CHARCOAL, inject = true,
                                               holder = WOBBUFFET, partnerSpecies = RATTATA})
SCENARIOS["injected-magnetpull-left"] = foe(1, {path = "switchprobe", item = ITEM_CHARCOAL, inject = true,
                                                holder = MAGNEMITE, partnerSpecies = SKARMORY})

-- "slot" is the foe battler under test.
SCENARIOS["collision-left"] = {collision = true, slot = 1, spikes = true}
SCENARIOS["collision-right"] = {collision = true, slot = 3, spikes = true}
SCENARIOS["collision-cleared-right"] = {collision = true, slot = 3}
SCENARIOS["collision-live-right"] = {collision = true, slot = 3, spikes = true, live = true}

local scenario = assert(SCENARIOS[CFG.scenario], "unknown scenario")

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
-- Battle messages
---------------------------------------------------------------------------
local PUNCTUATION = {[0x00] = " ", [0xAB] = "!", [0xAC] = "?", [0xAD] = ".", [0xAE] = "-",
                     [0xB4] = "'", [0xB8] = ",", [0x1B] = "e", [0xFE] = " ", [0xFA] = " ", [0xFB] = " "}

local function message(address)
    local text = {}
    for i = 0, 119 do
        local c = emu:read8((address or S.gDisplayedStringBattle) + i)
        if c == 0xFF then break end
        if c >= 0xBB and c <= 0xD4 then text[#text + 1] = string.char(65 + c - 0xBB)
        elseif c >= 0xD5 and c <= 0xEE then text[#text + 1] = string.char(97 + c - 0xD5)
        elseif c >= 0xA1 and c <= 0xAA then text[#text + 1] = string.char(48 + c - 0xA1)
        else text[#text + 1] = PUNCTUATION[c] or "" end
    end
    return table.concat(text)
end

local battleStarted, armed, phase, lastMessage = false, false, 0, ""
local probing = false
local function watchMessages()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", phase, text)
    end
end

---------------------------------------------------------------------------
-- Battle state
---------------------------------------------------------------------------
local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end
local function hp(battler) return emu:read16(mon(battler, HP)) end
local function allHp() return hp(0), hp(1), hp(2), hp(3) end
local function absent(battler) return (emu:read8(S.gAbsentBattlerFlags) >> battler) & 1 end
local function linkFlag() return emu:read32(S.gBattleTypeFlags) & BATTLE_TYPE_LINK end
local function actingBattler()
    return emu:read8(S.gBattlerByTurnOrder + emu:read8(S.gCurrentTurnActionNumber))
end

local function logSlots(tag)
    local fields = {}
    for battler = 0, 3 do
        for _, value in ipairs({hp(battler), emu:read8(mon(battler, ABILITY)), absent(battler),
                                emu:read16(mon(battler, 0))}) do
            fields[#fields + 1] = value
        end
    end
    log("slots", tag, table.unpack(fields))
end

local function logItemsAndPp()
    local items, pp = {}, {}
    for battler = 0, 3 do
        items[#items + 1] = emu:read16(mon(battler, ITEM))
        for move = 0, 3 do pp[#pp + 1] = emu:read8(mon(battler, PP + move)) end
    end
    log("items", table.unpack(items))
    log("pp", table.unpack(pp))
end

---------------------------------------------------------------------------
-- Follow-up records
---------------------------------------------------------------------------
-- Substructure positions for personality % 24, as G, A, E, M in storage order.
local ORDERS = {"GAEM", "GAME", "GEAM", "GEMA", "GMAE", "GMEA", "AGEM", "AGME", "AEGM", "AEMG",
                "AMGE", "AMEG", "EGAM", "EGMA", "EAGM", "EAMG", "EMGA", "EMAG", "MGAE", "MGEA",
                "MAGE", "MAEG", "MEGA", "MEAG"}

local function partyMon(index)
    local at = S.gPlayerParty + 100 * index
    local personality, otId = emu:read32(at), emu:read32(at + 4)
    local order = ORDERS[personality % 24 + 1]
    local function word(sub, offset)
        local position = order:find(sub, 1, true) - 1
        return emu:read32(at + 32 + 12 * position + offset) ~ personality ~ otId
    end
    local growth = word("G", 0)
    return growth & 0xFFFF, growth >> 16, (word("M", 4) >> 31) & 1,
           emu:read16(at + 86), emu:read16(at + 88), personality
end

local function givenExp() return emu:read8(emu:read32(S.gBattleStruct) + GIVEN_EXP) end

local function logFollow()
    for i = 0, 2 do log("party", i, partyMon(i)) end
    local index, ids = {}, {}
    for battler = 0, 3 do
        index[#index + 1] = emu:read16(S.gBattlerPartyIndexes + 2 * battler)
        ids[#ids + 1] = emu:read32(mon(battler, BATTLE_MON_PERSONALITY))
    end
    log("index", table.unpack(index))
    log("ids", table.unpack(ids))
    log("flags", emu:read8(S.gAbsentBattlerFlags), givenExp())
    if scenario.collision then
        local hps = {}
        for i = 0, 5 do hps[#hps + 1] = emu:read16(S.gEnemyParty + 100 * i + 86) end
        log("foes", table.unpack(hps))
    end
end

local function partyIndex(battler) return emu:read16(S.gBattlerPartyIndexes + 2 * battler) end

local function setCollisionBreakpoints()
    emu:setBreakpoint(function()
        local battler = emu:read8(S.gActiveBattler)
        if not battleStarted or battler % 2 == 0 then return end
        local pending = emu:read32(S.gBattleStruct) + MON_TO_SWITCH
        log("pick", battler, emu:readRegister("r1"), partyIndex(1), partyIndex(3),
            emu:read8(pending + 1), emu:read8(pending + 3))
    end, S.BtlController_EmitChosenMonReturnValue)

    local checked = {}
    emu:setBreakpoint(function()
        if not battleStarted or not isCb2("BattleMainCB2") then return end
        for battler = 0, 3 do
            if hp(battler) == 0 and absent(battler) == 0 and emu:read16(mon(battler, 0)) ~= 0 then
                local record = table.concat({battler, partyIndex(battler), givenExp()}, "|")
                if record ~= checked[battler] then
                    checked[battler] = record
                    log("faintcheck", record)
                end
            end
        end
    end, S.HandleFaintedMonActions)
end

local lastGetexp, lastMark, lookups = "", "", {}
local function setFollowBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local battler = emu:read8(S.gBattlerFainted)
        local record = table.concat({battler, emu:read8(mon(battler, ABILITY)),
                                     emu:read16(mon(battler, ITEM)), givenExp()}, "|")
        if record ~= lastGetexp then
            lastGetexp = record
            log("getexp", record)
        end
        if scenario.collision then
            local mark = table.concat({battler, partyIndex(battler), givenExp()}, "|")
            if mark ~= lastMark then
                lastMark = mark
                log("expmark", mark)
            end
        end
    end, S.Cmd_getexp)

    local ok, err = pcall(function()
        for battler = 0, 3 do
            emu:setWatchpoint(function()
                if not battleStarted or not isCb2("BattleMainCB2") then return end
                log("write", battler, string.format("%08x", emu:readRegister("pc")),
                    emu:read8(mon(battler, ABILITY)))
            end, mon(battler, ABILITY), C.WATCHPOINT_TYPE.WRITE)
        end
    end)
    if not ok then log("nowatch", tostring(err)) end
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

-- The value this call must return, or nil to leave the RNG alone.
local function roll(caller)
    local sites = CFG.sites
    if within(caller, sites.BattleAI_SetupAIData) then return scenario.aim end
    if within(caller, sites.Cmd_metronome) then return THUNDERBOLT - 1 end
    if within(caller, sites.GetMoveTarget) then return scenario.survivor end
    if within(caller, sites.Cmd_critcalc) then return 1 end -- no critical hit
    if within(caller, sites.Cmd_adjustnormaldamage) then return 0 end -- full damage
    if within(caller, sites.Cmd_accuracycheck) then return 0 end -- hit
    if within(caller, sites.Cmd_seteffectwithchance) then return 99 end -- no paralysis
    if within(caller, sites.ShouldSwitchIfNaturalCure) then return 1 end
    -- Follow-up only: the AI's roll to switch to a Pokemon that absorbs the move.
    if sites.FindMonThatAbsorbsOpponentsMove and within(caller, sites.FindMonThatAbsorbsOpponentsMove) then return 1 end
    -- Collision cases only: Roar drags in foe party index 3.
    if scenario.collision and within(caller, sites.Cmd_forcerandomswitch) then return 3 end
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
        if not armed or phase ~= 0 or actingBattler() ~= scenario.user then return end
        phase = 1
        logSlots("decision")
        log("before", allHp())
        if scenario.link then setLinkFlag(true) end
        log("chosen", emu:read8(emu:read32(S.gBattleStruct) + MOVE_TARGET + scenario.user),
            emu:read16(S.gChosenMoveByBattler + 2 * scenario.user), linkFlag())
    end, S.HandleAction_UseMove)

    -- The redirect in HandleAction_UseMove asks for a candidate's turn order.
    emu:setBreakpoint(function()
        if phase == 1 and within(emu:readRegister("lr") & ~1, CFG.sites.HandleAction_UseMove) then
            log("gate", "order", linkFlag(), emu:readRegister("r0"))
        end
    end, S.GetBattlerTurnOrderNum)

    -- GetMoveTarget counts the opposing Lightning Rods before it redirects.
    emu:setBreakpoint(function()
        local caller = emu:readRegister("lr") & ~1
        if phase == 1 and within(caller, CFG.sites.GetMoveTarget) then
            log("gate", "count", linkFlag(), emu:readRegister("r1"))
        end
        if CFG.follow and battleStarted and scenario.lookup and (emu:readRegister("r2") & 0xFF) == scenario.lookup then
            local key = (emu:readRegister("r0") & 0xFF) .. "@" .. caller
            if not lookups[key] then
                lookups[key] = true
                log("lookup", emu:readRegister("r0") & 0xFF, scenario.lookup, string.format("%08x", caller))
            end
        end
    end, S.AbilityBattleEffects)

    emu:setBreakpoint(function()
        if phase == 1 and scenario.link then setLinkFlag(true) end
    end, S.GetMoveTarget)

    -- The AI reaches this only when nothing earlier in ShouldSwitch keeps the
    -- foe in. It returns at once unless a damaging move last landed on the foe.
    if CFG.follow then
        emu:setBreakpoint(function()
            if not battleStarted then return end
            local battler = emu:read8(S.gActiveBattler)
            log("absorb", battler, emu:read16(S.gLastLandedMoves + 2 * battler))
        end, S.FindMonThatAbsorbsOpponentsMove)
    end

    local lastAct = ""
    emu:setBreakpoint(function()
        if CFG.follow and battleStarted then
            local record = table.concat({emu:read8(S.gBattlerAttacker), emu:read16(S.gCurrentMove),
                                         emu:read8(S.gBattlerTarget)}, "|")
            if record ~= lastAct then
                lastAct = record
                log("act", record)
            end
        end
        if phase ~= 1 then return end
        log("cancel", emu:read16(S.gCurrentMove), emu:read8(S.gBattlerTarget), linkFlag())
    end, S.Cmd_attackcanceler)

    emu:setBreakpoint(function()
        if phase ~= 1 then return end
        if scenario.link then setLinkFlag(false) end
        local h0, h1, h2, h3 = allHp()
        log("after", h0, h1, h2, h3)
        phase, armed = 2, false
    end, S.HandleAction_ActionFinished)

    if scenario.link then
        -- A link battle never reaches the state these cases build (the flag stops
        -- the foe's faint being recorded), so only the handling of the holder's
        -- faint is flagged. The flag is cleared before the next battle script.
        local flagged = false
        emu:setBreakpoint(function()
            if not flagged and hp(scenario.slot) == 0 and absent(scenario.slot) == 0 and linkFlag() == 0 then
                setLinkFlag(true)
                flagged = true
                log("faint", linkFlag())
            end
        end, S.HandleFaintedMonActions)
        emu:setBreakpoint(function()
            if flagged then setLinkFlag(false) flagged = false end
        end, S.BattleScriptExecute)

        -- No link partner exists, so clear the flag before a controller command.
        emu:setBreakpoint(function() if phase == 1 then setLinkFlag(false) end end, S.PrepareBufferDataTransfer)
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

-- {species, level, move in all four slots, item} for battlers 1 and 3.
local function foeParty()
    local party = {}
    if scenario.collision then
        -- Fixed damage and immunity make the AI rate Night Shade users at zero.
        return {{RHYHORN, 10, NIGHT_SHADE, ITEM_CHARCOAL}, {RATTATA, 5, NIGHT_SHADE},
                {SHEDINJA, 10, LEECH_LIFE}, {SNORLAX, 50, NIGHT_SHADE}}
    elseif scenario.path then
        local at = scenario.slot == 1 and 1 or 2
        local path = scenario.path
        local move = path == "selfdestruct" and SELF_DESTRUCT or SPLASH
        party[3 - at] = {SNORLAX, 40, path == "endturn" and SANDSTORM or SPLASH}
        if path == "spikes" then
            party[at] = {RATTATA, 10, SPLASH}
            party[3] = {scenario.holder, 10, SPLASH, scenario.item}
        else
            party[at] = {scenario.holder, 10, move, scenario.item}
        end
    elseif scenario.foeSide then
        local at = scenario.slot == 1 and 1 or 2
        party[at] = {scenario.holder, 10, SPLASH}
        party[3 - at] = {SNORLAX, 40, SPLASH}
    else
        local at = scenario.user == 1 and 1 or 2
        party[at] = {scenario.foeSpecies or PIDGEY, scenario.foeLevel or 10, scenario.move}
        party[3 - at] = {RATTATA, 5, SPLASH}
        -- One to replace the knocked out Rattata and one to switch to.
        if scenario.spares then
            local first, second = scenario.spares[1], scenario.spares[2]
            party[3] = {first, 5, SPLASH}
            party[4] = {second, second == VAPOREON and 40 or 5, SPLASH}
        end
    end
    return party
end

-- Point the Twins at a two Pokemon custom moveset party held in EWRAM.
local function patchTrainer()
    local members = foeParty()
    local held = false
    for _, member in ipairs(members) do held = held or (member[4] or 0) ~= 0 end
    for i, member in ipairs(members) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, member[2])
        emu:write16(at + 4, member[1])
        if held then emu:write16(at + 6, member[4] or 0) end
        for move = 0, 3 do emu:write16(at + (held and 8 or 6) + 2 * move, member[3]) end
    end
    local entry = S.gTrainers + TRAINER_SIZE * TRAINER_TWINS_ELI_ANNE
    local function patch(offset, value)
        emu.memory.cart0:write8(entry - 0x08000000 + offset, value)
        assert(emu:read8(entry + offset) == value, "trainer patch did not take")
    end
    assert(emu:read8(entry + 0x18) == 1, "not a double battle trainer")
    patch(0x00, held and 3 or 1) -- F_TRAINER_PARTY_CUSTOM_MOVESET, _HELD_ITEM
    patch(0x20, #members) -- partySize
    for i = 0, 3 do patch(0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
end

-- {species, level, moves} for battlers 0 and 2.
local function playerParty()
    if scenario.collision then
        return {{EXPLOUD, 100, {ROAR, PERISH_SONG, SPIKES, SPLASH}},
                {EXPLOUD, 100, {WATER_GUN, FLAMETHROWER, THUNDERBOLT, SPLASH}}}
    end
    local starmie = {STARMIE, 50, {WATER_GUN, SPLASH, 0, 0}}
    local path = scenario.path
    if path == "afterplayer" then
        -- The weak one shares the foe holder's party index and faints first.
        starmie = {STARMIE, 50, {WATER_GUN, SPLASH, 0, 0}}
        local weak, reserve = {RATTATA, 5, {SPLASH, SPLASH, 0, 0}}, {RATTATA, 30, {SPLASH, SPLASH, 0, 0}}
        if scenario.slot == 1 then return {weak, starmie, reserve} end
        return {starmie, weak, reserve}
    elseif path == "switchprobe" then
        return {starmie, {scenario.partnerSpecies, 30, {SPLASH, SPLASH, 0, 0}}, {RATTATA, 30, {SPLASH, SPLASH, 0, 0}}}
    elseif path == "spikes" then
        starmie = {STARMIE, 50, {WATER_GUN, SPLASH, SPIKES, 0}}
    elseif path == "direct" and scenario.inject then
        return {starmie, {RATTATA, 30, {THUNDERBOLT, SPLASH, 0, 0}}}
    end
    if path then return {starmie, {RATTATA, 30, {SPLASH, SPLASH, 0, 0}}} end
    if scenario.foeSide then return {starmie, {RATTATA, 30, {scenario.move, SPLASH, 0, 0}}} end
    local party = {}
    party[scenario.slot // 2 + 1] = {scenario.holder, 20, {TACKLE, SPLASH, 0, 0}}
    if scenario.leftover then
        starmie = {scenario.survivorSpecies or STARMIE, 50,
                   {ICE_BEAM, SPLASH, scenario.probe and scenario.probe[1] or 0, 0}}
    end
    party[scenario.survivor // 2 + 1] = starmie
    return party
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    local party = playerParty()
    for slot, member in ipairs(party) do
        local item = not scenario.foeSide and slot == scenario.slot // 2 + 1 and scenario.item or 0
        call("ScriptGiveMon", member[1], member[2], item)
    end
    if scenario.abilityNum then
        emu:write8(PARTY + 0x80, scenario.abilityNum)
        call("SetMonData", S.gPlayerParty + (scenario.slot // 2) * 100, MON_DATA_ABILITY_NUM, PARTY + 0x80)
    end
    if scenario.revive then call("AddBagItem", ITEM_REVIVE, 1) end
    for slot, member in ipairs(party) do
        for i, move in ipairs(member[3]) do
            call("SetMonMoveSlot", S.gPlayerParty + (slot - 1) * 100, move, i - 1)
        end
    end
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
    error("battle never asked for an action; last message: " .. lastMessage)
end

local function toPlayerMenu()
    for _ = 1, 100 do
        for _ = 1, 90 do
            if awaitingAction(0) or awaitingAction(2) then wait(30) return end
            coroutine.yield()
        end
        press(B, 1)
    end
    shot("no-action-menu")
    error("battle never asked for an action; last message: " .. lastMessage)
end

local function chooseMove(battler, slot, target)
    toActionMenu(battler)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    if CFG.follow then log("asked", battler) end
    press(LEFT) press(UP)
    if slot == 1 or slot == 3 then press(RIGHT) end
    if slot == 2 or slot == 3 then press(DOWN) end
    press(A, 10)
    if not target then return end
    waitFor("target menu", 300, function() return controller(battler, "HandleInputChooseTarget") end)
    for _ = 1, 4 do
        if emu:read8(S.gMultiUsePlayerCursor) == target then break end
        press(RIGHT)
    end
    assert(emu:read8(S.gMultiUsePlayerCursor) == target, "could not select the target")
    shot("target")
    press(A, 10)
end

local function turnMenu()
    toPlayerMenu()
    log("menu", allHp())
    logSlots("menu")
    logItemsAndPp()
    if CFG.follow then logFollow() end
end

-- A turn's choices, keyed by battler. A player Pokemon that has fainted is
-- not asked.
local function turn(choices)
    for _, battler in ipairs({0, 2}) do
        local choice = choices[battler]
        if choice then chooseMove(battler, choice.slot, choice.target) end
    end
    wait(30)
end

local function splashTurn()
    local choices = {}
    for _, battler in ipairs({0, 2}) do
        if hp(battler) > 0 then choices[battler] = SPLASH_CHOICE end
    end
    turn(choices)
end

-- The turns up to and including the recorded one.
local function playFoeSide()
    turnMenu()
    local knockout = scenario.ko and {slot = 0, target = scenario.slot} or SPLASH_CHOICE
    armed = true
    turn({[0] = knockout, [2] = {slot = 0, target = scenario.survivor}})
end

local function playAllySide()
    turnMenu()
    local me, partner = scenario.survivor, scenario.slot
    local knockout = scenario.collide and {slot = 0, target = scenario.fodder} or SPLASH_CHOICE
    turn({[me] = knockout, [partner] = SPLASH_CHOICE})
    turnMenu()
    armed = not scenario.later
    turn({[me] = scenario.ko and {slot = 0, target = partner} or SPLASH_CHOICE, [partner] = SPLASH_CHOICE})
    if scenario.later then
        turnMenu()
        armed = true
        splashTurn()
    end
end

local function playLeftover()
    turnMenu()
    local me, partner = scenario.survivor, scenario.slot
    local knockout = scenario.collide and {slot = 0, target = scenario.fodder} or SPLASH_CHOICE
    turn({[me] = knockout, [partner] = SPLASH_CHOICE})
    turnMenu()
    turn({[me] = scenario.ko and {slot = 0, target = partner} or SPLASH_CHOICE, [partner] = SPLASH_CHOICE})
    turnMenu()
    local probe = scenario.probe
    -- A single target move asks for one while two or more others can be hit.
    local others = hp(scenario.fodder) > 0 or hp(partner) > 0
    local target = others and probe and probe[2] and scenario.user or nil
    local choices = {[me] = probe and {slot = 2, target = target} or SPLASH_CHOICE}
    if hp(partner) > 0 then choices[partner] = SPLASH_CHOICE end
    turn(choices)
    if scenario.spares then
        turnMenu()
        splashTurn()
    end
    turnMenu()
    shot("after-probe")
    log("continued", 1)
end

---------------------------------------------------------------------------
-- The Bag and the party menu
---------------------------------------------------------------------------
local function chooseAction(battler, which)
    toActionMenu(battler)
    press(LEFT) press(UP)
    if which == "bag" then press(RIGHT) else press(DOWN) end
    press(A, 10)
    waitFor(which, 600, function() return not isCb2("BattleMainCB2") end)
    wait(120)
end

local function partyHp(slot) return emu:read16(S.gPlayerParty + 100 * slot + 86) end

local function cursorTo(wanted)
    for _ = 1, 10 do
        local slot = emu:read8(S.gPartyMenu + 9)
        if slot < 6 and wanted(slot) then return slot end
        press(DOWN, 20)
    end
    shot("party-cursor")
    error("could not reach the wanted party slot")
end

local function backToBattle(key, limit)
    for _ = 1, limit do
        if isCb2("BattleMainCB2") then return end
        press(key, 45)
    end
    shot("stuck-outside-battle")
    error("did not return to the battle screen")
end

-- Send in a replacement for a fainted player Pokemon.
local function replaceFainted()
    for i = 1, 400 do
        if not isCb2("BattleMainCB2") then break end
        wait(30)
        if i % 3 == 0 then press(B, 1) end
    end
    wait(120)
    cursorTo(function(slot) return slot >= 2 and partyHp(slot) > 0 end)
    shot("replacement")
    press(A, 45)
    press(A, 45)
    backToBattle(A, 8)
end

local function playRevive()
    turnMenu()
    local me, partner = scenario.survivor, scenario.slot
    local knockout = scenario.collide and {slot = 0, target = scenario.fodder} or SPLASH_CHOICE
    turn({[me] = knockout, [partner] = SPLASH_CHOICE})
    turnMenu()
    turn({[me] = {slot = 0, target = partner}, [partner] = SPLASH_CHOICE})
    turnMenu()
    chooseAction(me, "bag")
    shot("bag")
    press(A, 40) -- the Revive
    press(A, 90) -- USE
    cursorTo(function(slot) return partyHp(slot) == 0 end)
    shot("revive-target")
    press(A, 120)
    shot("revive-used")
    backToBattle(A, 12)
    log("revived", partner)
    -- If the game asks the revived partner to act in the same turn, use Splash.
    for _ = 1, 150 do
        if awaitingAction(partner) then
            log("same-turn", partner)
            chooseMove(partner, 1)
            break
        end
        coroutine.yield()
    end
    turnMenu()
    shot("after-revive")
    splashTurn()
    turnMenu()
    shot("revived-acted")
    log("continued", 1)
end

local function playFoePath()
    local path = scenario.path
    turnMenu()
    if scenario.inject then
        local at = emu:read32(S.gBattleStruct) + GIVEN_EXP
        local old = emu:read8(at)
        local new = old | (1 << emu:read16(S.gBattlerPartyIndexes + 2 * scenario.slot))
        emu:write8(at, new)
        log("inject", old, new)
    end
    local strong = path == "afterplayer" and scenario.slot == 3 and 0 or (path == "afterplayer" and 2 or 0)
    local other = 2 - strong
    local hit = {slot = 0, target = scenario.slot}
    if path == "direct" then
        turn({[0] = hit, [2] = scenario.inject and {slot = 0, target = scenario.survivor} or SPLASH_CHOICE})
    elseif path == "afterplayer" then
        local choices = {[strong] = {slot = 0, target = other}, [other] = SPLASH_CHOICE}
        turn(choices)
        replaceFainted()
        turnMenu()
        turn({[strong] = hit, [other] = SPLASH_CHOICE})
    elseif path == "selfdestruct" or path == "endturn" then
        splashTurn()
    elseif path == "spikes" then
        turn({[0] = {slot = 2}, [2] = SPLASH_CHOICE})
        turnMenu()
        turn({[0] = hit, [2] = SPLASH_CHOICE})
    elseif path == "switchprobe" then
        turn({[0] = hit, [2] = SPLASH_CHOICE})
        turnMenu()
        chooseMove(0, 1)
        chooseAction(2, "pokemon")
        cursorTo(function(slot) return slot >= 2 and partyHp(slot) > 0 end)
        press(A, 45)
        press(A, 90) -- SHIFT
        if isCb2("BattleMainCB2") then
            log("switched", 2)
        else
            log("switchmsg", message(S.gStringVar4))
            shot("switch-prevented")
            press(A, 45)
            backToBattle(B, 8)
            chooseMove(2, 1)
        end
        wait(30)
    end
    turnMenu()
    shot("after-faint")
    splashTurn()
    turnMenu()
    log("continued", 1)
end

local function playCollision()
    local slot, other = scenario.slot, 4 - scenario.slot
    local function both(first, second)
        turn({[0] = first, [2] = second or {slot = 3}})
    end
    local function knockOut(target)
        -- Only a super effective move reaches Shedinja; Water Gun is for the rest.
        turnMenu()
        local move = emu:read16(mon(target, 0)) == SHEDINJA and 1 or 0
        both({slot = 3}, {slot = move, target = target})
    end
    turnMenu()
    both({slot = 0, target = 1})
    turnMenu()
    both({slot = 1})
    turnMenu()
    both({slot = scenario.spikes and 2 or 3})
    turnMenu()
    both({slot = 3})
    turnMenu()
    both({slot = 3})
    turnMenu()
    shot("after-switches")
    both({slot = 3}, {slot = emu:read16(mon(slot == 3 and 1 or 3, 0)) == SHEDINJA and 1 or 0, target = other})
    knockOut(other)
    if not scenario.live then
        knockOut(slot)
        turnMenu()
        shot("after-faint")
    else
        turnMenu()
    end
    probing = true
    both({slot = 3}, {slot = 2, target = other})
    turnMenu()
    shot("after-probe")
    log("continued", 1)
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    if CFG.follow then setFollowBreakpoints() end
    if scenario.collision then setCollisionBreakpoints() end
    startBattle()
    if scenario.collision then return playCollision() end
    if scenario.leftover then return playLeftover() end
    if scenario.revive then return playRevive() end
    if scenario.path then return playFoePath() end
    if scenario.foeSide then playFoeSide() else playAllySide() end
    turnMenu()
    shot("menu-after-move")
    phase = 3 -- one more turn, to show the battle goes on; never link flagged
    splashTurn()
    turnMenu()
    log("continued", 1)
end)

-- A picture of the Lightning Rod message, once it has had time to print.
local countdown
local function watchScreen()
    if countdown == nil and (phase == 1 or probing) and lastMessage:find("took the attack") then countdown = 90 end
    if countdown and countdown >= 0 then
        if countdown == 0 then shot("took-the-attack") end
        countdown = countdown - 1
    end
end

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    watchMessages()
    watchScreen()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
