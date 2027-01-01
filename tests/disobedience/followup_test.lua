-- Disobedience follow-up cases, autorun inside mGBA 0.11. followup.py prepends a
-- CFG table (the case, symbols, stub bytes, roll sites and paths).
--
-- Fixture: a new game with no badges (saved once per ROM as an mGBA state and
-- reloaded by every case), a player party built with the game's own functions,
-- and the Youngster Ben trainer battle (Twins for doubles). The trainer's table
-- entry is patched in the emulator's copy of the ROM to read a custom party from
-- EWRAM. The disobedient Pokemon's original Trainer name is changed, so it obeys
-- like a traded Pokemon. At the first action menu every battler's HP and max HP
-- are set to 500, in gBattleMons and its party record, and any starting status
-- is written to both.
--
-- Turns are then chosen from the ordinary battle menus. Chance rolls are decided
-- by writing gRngValue as Random() is entered from a named function, so the
-- handlers themselves are not changed:
--   IsMonDisobedient   the case's rolls on the first selection, 0 (obey) later
--   GetMoveTarget      the case's battler for a player user, 0 for a foe
--   Cmd_metronome, Cmd_trychoosesleeptalkmove, Cmd_setmultihitcounter
--                      the case's called move, slot and hit count
--   Cmd_critcalc 1 (no critical hit), damage rolls 0 (full damage),
--   Cmd_accuracycheck 0 (hit), Cmd_seteffectwithchance and SetMoveEffect 0,
--   paralysis and contact Ability rolls 1 (no effect)
--
-- Records, one per line, fields split by "|" and lists by ",":
--   use|turn|actor|hp|status1|status2|status3       an action starts
--   done|turn|actor|move|target|hp|status1|status2|status3|pp
--   gate|turn|actor|move|effect|mult|power|type|markers|status1|typeflags
--   branch|turn|actor|result|script|calledMove|target
--   jump|turn|actor|effect|mult|power|type|markers|calledMove
--   canc / acc|turn|actor|target|move|effect|mult|markers
--   dmg|turn|actor|target|move|mult|markers|effect|targetHp|damage
--   msg|turn|actor|text
--   rand|turn|actor|return address|forced
--   menu|turn|battler|selection
-- "markers" is (gHitMarker >> 16) & 7: hit airborne 1, underground 2, underwater 4.

local MAILBOX, STUB, PARTY, SCRATCH = 0x0203FC00, 0x0203FD00, 0x0203FE00, 0x0203FF00
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S, C = CFG.sym, CFG.case

local TRAINER_BEN, TRAINER_TWINS, TRAINER_SIZE, TRAINER_MON_SIZE = 89, 484, 0x28, 16
local FLAG_SYS_POKEMON_GET = 0x828
local BATTLE_TYPE_LINK, BATTLE_TYPE_POKEDUDE = 1 << 1, 1 << 16
local MON_DATA_OT_NAME = 7
local MOVE_EFFECT_BYTE, DMG_MULTIPLIER, DYNAMIC_TYPE, TURN_COUNTER = 3, 0x0E, 0x13, 0x13
local MON_SIZE, BATTLE_MON_SIZE = 100, 0x58
local PP, HP, MAXHP, STATUS1, STATUS2 = 0x24, 0x28, 0x2C, 0x4C, 0x50
local OT_NAME = {0xCE, 0xCC, 0xBB, 0xBE, 0xBF, 0xFF} -- "TRADE"
local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD
local FIXTURE_HP = 500
local PARTY_STATUS, PARTY_HP, PARTY_MAXHP = 80, 86, 88 -- in struct Pokemon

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
local battleStarted, actor, selection = false, -1, 0
local obeyRolls, hitRolls = 0, 0

local function turn() return emu:read8(S.gBattleResults + TURN_COUNTER) + 1 end
local function battlers() return C.double and 4 or 2 end
local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end

local function list(read)
    local values = {}
    for b = 0, 3 do values[#values + 1] = b < battlers() and read(b) or 0 end
    return table.concat(values, ",")
end

local function hps() return list(function(b) return emu:read16(mon(b, HP)) end) end
local function status1() return list(function(b) return emu:read32(mon(b, STATUS1)) end) end
local function status2() return list(function(b) return emu:read32(mon(b, STATUS2)) end) end
local function status3() return list(function(b) return emu:read32(S.gStatuses3 + 4 * b) end) end

local function effectByte() return emu:read8(S.gBattleCommunication + MOVE_EFFECT_BYTE) end
local function multiplier() return emu:read8(S.gBattleScripting + DMG_MULTIPLIER) end
local function power() return emu:read16(S.gDynamicBasePower) end
local function moveType() return emu:read8(emu:read32(S.gBattleStruct) + DYNAMIC_TYPE) end
local function markers() return (emu:read32(S.gHitMarker) >> 16) & 7 end
local function currentMove() return emu:read16(S.gCurrentMove) end
local function attacker() return emu:read8(S.gBattlerAttacker) end
local function target() return emu:read8(S.gBattlerTarget) end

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

local lastMessage = ""
local function watchMessages()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", turn(), actor, text)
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

-- The value this call must return, or nil to leave the RNG alone.
local function roll(caller)
    local sites = CFG.sites
    local function from(name) return sites[name] and within(caller, sites[name]) end
    if from("IsMonDisobedient") then
        obeyRolls = obeyRolls + 1
        local rolls = selection == 1 and C.obey or {0}
        if not rolls[obeyRolls] then log("error", "unexpected obedience roll " .. obeyRolls) end
        return rolls[obeyRolls]
    end
    if from("GetMoveTarget") then return attacker() % 2 == 0 and C.retarget or 0 end
    if from("Cmd_metronome") then return C.metronome - 1 end
    if from("Cmd_trychoosesleeptalkmove") then return 1 end -- slot 1
    if from("Cmd_setmultihitcounter") then
        hitRolls = hitRolls + 1
        return 1 -- three hits
    end
    if from("Cmd_critcalc") then return 1 end
    if from("Cmd_adjustnormaldamage") or from("Cmd_adjustnormaldamage2") then return 0 end
    if from("Cmd_accuracycheck") then return 0 end
    if from("Cmd_seteffectwithchance") or from("SetMoveEffect") then return 0 end
    if from("AtkCanceller_UnableToUseMove") or from("AbilityBattleEffects") then return 1 end
end

local function setTypeFlag(flag, on)
    local flags = emu:read32(S.gBattleTypeFlags)
    emu:write32(S.gBattleTypeFlags, on and (flags | flag) or (flags & ~flag))
end

local function scriptName(address)
    for name, value in pairs(CFG.scripts) do
        if value == address then return name end
    end
    return "other"
end

local returnSet, gatePending = false, false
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
        log("rand", turn(), actor, string.format("%08x", caller), value or "-")
    end, S.Random)

    emu:setBreakpoint(function()
        if not battleStarted then return end
        actor = emu:read8(S.gBattlerByTurnOrder + emu:read8(S.gCurrentTurnActionNumber))
        log("use", turn(), actor, hps(), status1(), status2(), status3())
    end, S.HandleAction_UseMove)

    emu:setBreakpoint(function()
        if not battleStarted or actor < 0 then return end
        log("done", turn(), actor, currentMove(), target(), hps(), status1(), status2(), status3(),
            list(function(b)
                return b == C.attacker and emu:read8(mon(b, PP)) * 100 + emu:read8(mon(b, PP + 1)) or 0
            end))
        if actor == C.attacker then shot("after-action") end
        actor = -1
    end, S.HandleAction_ActionFinished)

    local function returned()
        if not gatePending then return end
        gatePending = false
        local result = emu:readRegister("r0") & 0xFF
        if C.flag then
            setTypeFlag(C.flag == "link" and BATTLE_TYPE_LINK or BATTLE_TYPE_POKEDUDE, false)
        end
        log("branch", turn(), actor, result,
            result == 0 and "-" or scriptName(emu:read32(S.gBattlescriptCurrInstr)),
            result == 2 and emu:read16(S.gCalledMove) or 0, target())
    end

    emu:setBreakpoint(function()
        if not battleStarted or attacker() ~= C.attacker then return end
        if C.flag and selection == 1 then
            setTypeFlag(C.flag == "link" and BATTLE_TYPE_LINK or BATTLE_TYPE_POKEDUDE, true)
        end
        obeyRolls = 0
        gatePending = true
        log("gate", turn(), actor, currentMove(), effectByte(), multiplier(), power(), moveType(),
            markers(), emu:read32(mon(C.attacker, STATUS1)), emu:read32(S.gBattleTypeFlags))
        if not returnSet then
            returnSet = true
            emu:setBreakpoint(returned, emu:readRegister("lr") & ~1)
        end
    end, S.IsMonDisobedient)

    emu:setBreakpoint(function()
        if not battleStarted then return end
        log("jump", turn(), actor, effectByte(), multiplier(), power(), moveType(), markers(),
            emu:read16(S.gCalledMove))
    end, S.Cmd_jumptocalledmove)

    for kind, name in pairs({canc = "Cmd_attackcanceler", acc = "Cmd_accuracycheck"}) do
        emu:setBreakpoint(function()
            if not battleStarted then return end
            log(kind, turn(), actor, target(), currentMove(), effectByte(), multiplier(), markers())
        end, S[name])
    end

    emu:setBreakpoint(function()
        if not battleStarted then return end
        log("dmg", turn(), actor, target(), currentMove(), multiplier(), markers(), effectByte(),
            emu:read16(mon(target(), HP)), emu:read32(S.gBattleMoveDamage))
    end, S.Cmd_adjustnormaldamage)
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
        -- A line now and then, so followup.py does not take the speech for a hang.
        if i % 100 == 0 then log("setup", i) end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
end

-- The overworld state after a new game, the same starting point for every case.
local function overworld()
    local existing = io.open(CFG.state, "rb")
    if existing then
        existing:close()
    else
        newGame()
        assert(emu:saveStateFile(CFG.state), "could not save the overworld state")
    end
    wait(5)
    assert(emu:loadStateFile(CFG.state), "could not load the overworld state")
    wait(30)
    assert(isCb2("CB2_Overworld"), "the saved state is not in the overworld")
end

local function patchRom(address, value)
    emu.memory.cart0:write8(address - 0x08000000, value)
    assert(emu:read8(address) == value, "ROM patch did not take")
end

local function patchTrainer()
    for i, foe in ipairs(C.foes) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, foe.level)
        emu:write16(at + 4, foe.species)
        emu:write16(at + 6, 0)
        for slot = 0, 3 do emu:write16(at + 8 + 2 * slot, foe.move) end
    end
    local id = C.double and TRAINER_TWINS or TRAINER_BEN
    local entry = S.gTrainers + TRAINER_SIZE * id
    assert(emu:read8(entry + 0x18) == (C.double and 1 or 0), "wrong trainer format")
    patchRom(entry, 3) -- custom moves and held items (here, none)
    patchRom(entry + 0x20, #C.foes)
    for i = 0, 3 do patchRom(entry + 0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
    emu:write16(S.gTrainerBattleOpponent_A, id)
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    for _, member in ipairs(C.party) do call("ScriptGiveMon", member.species, member.level, 0) end
    for index, member in ipairs(C.party) do
        local address = S.gPlayerParty + (index - 1) * MON_SIZE
        for slot = 1, 4 do call("SetMonMoveSlot", address, member.moves[slot] or 0, slot - 1) end
        if member.traded then
            for i, byte in ipairs(OT_NAME) do emu:write8(SCRATCH + i - 1, byte) end
            call("SetMonData", address, MON_DATA_OT_NAME, SCRATCH)
        end
    end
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

-- Run on until the player is asked to act. B advances messages.
local function nextMenu()
    for _ = 1, 200 do
        for _ = 1, 90 do
            if awaitingAction(0) then wait(30) return 0 end
            if C.double and awaitingAction(2) then wait(30) return 2 end
            coroutine.yield()
        end
        press(B, 1)
    end
    shot("stuck")
    error("battle never asked for an action; last message: " .. lastMessage)
end

local function chooseMove(battler, slot, chosenTarget)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    if slot == 1 then press(RIGHT) end
    press(A, 10)
    if not chosenTarget then return end
    waitFor("target menu", 300, function() return controller(battler, "HandleInputChooseTarget") end)
    for _ = 1, 4 do
        if emu:read8(S.gMultiUsePlayerCursor) == chosenTarget then break end
        press(RIGHT)
    end
    assert(emu:read8(S.gMultiUsePlayerCursor) == chosenTarget, "could not select the target")
    press(A, 10)
end

-- Battler 0 and 2 are the player's first and second party Pokemon, 1 and 3 the foe's.
local function partyRecord(b)
    return (b % 2 == 0 and S.gPlayerParty or S.gEnemyParty) + (b // 2) * MON_SIZE
end

local function setStatus(b, status)
    emu:write32(mon(b, STATUS1), status)
    emu:write32(partyRecord(b) + PARTY_STATUS, status)
end

local function fixtureState()
    for b = 0, battlers() - 1 do
        emu:write16(mon(b, HP), FIXTURE_HP)
        emu:write16(mon(b, MAXHP), FIXTURE_HP)
        emu:write16(partyRecord(b) + PARTY_HP, FIXTURE_HP)
        emu:write16(partyRecord(b) + PARTY_MAXHP, FIXTURE_HP)
    end
    if C.attackerStatus then setStatus(C.attacker, C.attackerStatus) end
    if C.foeStatus then setStatus(1, C.foeStatus) end
end

local function play()
    local menus = 0
    for _ = 1, 16 do
        local battler = nextMenu()
        if menus == 0 then fixtureState() menus = 1 end
        if battler == C.attacker then
            selection = selection + 1
            log("menu", turn(), battler, selection)
            if selection == 3 then shot("final-menu") return end
            local slot = selection == 1 and 0 or 1
            chooseMove(battler, slot, C.targets[selection])
        else
            chooseMove(battler, 0, nil)
        end
        wait(20)
    end
    error("too many action menus")
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    overworld()
    -- The state load restored EWRAM, so the stub is written again.
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    setBreakpoints()
    startBattle()
    play()
    log("end", emu:read8(S.gBattleOutcome))
end)

local finished = false
log("started", CFG.name)
callbacks:add("frame", function()
    if finished then return end
    watchMessages()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("finished", 1)
    end
end)
