-- Cancelled Focus Punch in double battles, autorun inside mGBA 0.11. run.py
-- prepends a CFG table (symbols, stub bytes, roll sites, scenario names, log and
-- screenshot folder).
--
-- Fixture: a new game, three player Pokemon and the Twins double battle. The
-- Twins' table entry is patched in the emulator's copy of the ROM to read two
-- level 70 Slowbro from EWRAM. Battler 0 is the player's left (Machamp), battler
-- 2 the right (Snorlax), and Rattata is on the bench. One savestate is taken in
-- the overworld and each scenario starts from it.
--
-- Only setup (new game, party, bag, battle start) calls game functions. Every
-- choice, including B to go back to the left Pokemon, is button input through
-- the battle menus, party menu and Bag. The foes use their own AI controller.
-- Chance rolls are decided by writing gRngValue as Random() is entered from a
-- named function: foes aim at battler 0, no critical hit, full damage, accuracy
-- passes, no added effect.
--
-- Records, one per line:
--   scenario|name
--   msg|text                                      each new battle message
--   precancel|move0                               battler 0's chosen move as B is handled
--   cancel|move0|link flag                        the same after it was handled
--   order|action0|action2|move0|move2             the choices as the turn is ordered
--   setup|battler                                 each Focus Punch setup script
--   menu|hp0|hp1|hp2|hp3|species0|species2|attack stage0|rage0|X Attacks
--   continued                                     one more whole turn was played
--   done | error|text

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S = CFG.sym

local RATTATA, MACHAMP, SLOWBRO, SNORLAX = 19, 68, 80, 143
local TACKLE, RAGE, SPLASH, FOCUS_PUNCH = 33, 99, 150, 264
local ITEM_X_ATTACK = 75
local FLAG_SYS_POKEMON_GET = 0x828
local TRAINER_TWINS_ELI_ANNE, TRAINER_SIZE = 484, 0x28
local TRAINER_MON_SIZE = 16 -- agbcc pads struct TrainerMonNoItemCustomMoves
local BATTLE_TYPE_LINK = 1 << 1
local BATTLE_MON_SIZE, STAT_ATK_STAGE, HP, STATUS2 = 0x58, 0x19, 0x28, 0x50
local STATUS2_RAGE = 1 << 23
local STATE_WAIT_ACTION_CHOSEN, B_ACTION_CANCEL_PARTNER = 1, 12
local PARTY_SLOT_ID = 9 -- slotId in gPartyMenu

local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

-- Left Pokemon (battler 0) move slots; the right one has SPLASH and FOCUS_PUNCH.
local LEFT_MOVES = {SPLASH, FOCUS_PUNCH, RAGE}
local RIGHT_MOVES = {SPLASH, FOCUS_PUNCH}

local splash = {slot = 0}
local punch = {slot = 1, target = 1}
local rage = {slot = 2, target = 1}
local bench = {switch = true}
local item = {item = true}

-- cancel: what battler 0 first chooses before the right Pokemon presses B.
-- left, right: the choices that are finally made. rageFirst: a turn of Rage
-- comes before the turn under test.
local SCENARIOS = {
    ["success"] = {left = punch, right = splash},
    ["interrupted"] = {left = punch, right = splash, foeMove = TACKLE},
    ["partner-switch"] = {left = punch, right = bench},
    ["switch"] = {left = bench, right = splash},
    ["item"] = {left = item, right = splash},
    ["plain-cancel"] = {cancel = splash, left = bench, right = splash},
    ["cancel-switch"] = {cancel = punch, left = bench, right = splash},
    ["cancel-item"] = {cancel = punch, left = item, right = splash},
    ["cancel-move"] = {cancel = punch, left = splash, right = splash},
    ["cancel-refocus"] = {cancel = punch, left = punch, right = splash},
    ["cancel-partner-punch"] = {cancel = punch, left = bench, right = {slot = 1, target = 3}},
    ["rage-item"] = {rageFirst = true, left = item, right = splash, foeMove = TACKLE},
    ["rage-cancel-item"] = {rageFirst = true, cancel = rage, left = item, right = splash, foeMove = TACKLE},
    -- The battle is flagged as a link battle only while B is handled.
    ["link-cancel-switch"] = {cancel = punch, left = bench, right = splash, link = true},
}

local scenario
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
    emu:screenshot(string.format("%s/%03d-%s-%s.png", CFG.dir, shots, CFG.current or "setup", name))
end

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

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

local battleStarted, lastMessage, focusShotAt = false, "", nil
local function watchMessages()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", text)
        if text:find("tightening") then focusShotAt = 45 end
    end
    if focusShotAt then
        focusShotAt = focusShotAt - 1
        if focusShotAt == 0 then
            focusShotAt = nil
            shot("tightening")
        end
    end
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function mon(battler, offset) return S.gBattleMons + BATTLE_MON_SIZE * battler + offset end
local function hp(battler) return emu:read16(mon(battler, HP)) end
local function chosenMove(battler) return emu:read16(S.gChosenMoveByBattler + 2 * battler) end
local function linkFlag() return emu:read32(S.gBattleTypeFlags) & BATTLE_TYPE_LINK end
local function setLinkFlag(on)
    local flags = emu:read32(S.gBattleTypeFlags)
    emu:write32(S.gBattleTypeFlags, on and (flags | BATTLE_TYPE_LINK) or (flags & ~BATTLE_TYPE_LINK))
end

local function within(address, range) return address >= range[1] and address < range[2] end

-- Make the next Random() return value: the inverse of ISO_RANDOMIZE1.
local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local cancelSeen = false
local function setBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local caller = emu:readRegister("lr") & ~1
        local sites = CFG.sites
        if within(caller, sites.BattleAI_SetupAIData) then force(0) -- aim at battler 0
        elseif within(caller, sites.Cmd_critcalc) then force(1)
        elseif within(caller, sites.Cmd_adjustnormaldamage) then force(0)
        elseif within(caller, sites.Cmd_accuracycheck) then force(0)
        elseif within(caller, sites.Cmd_seteffectwithchance) then force(99)
        end
    end, S.Random)

    -- Runs every frame. Act once, on the frame that will handle the right
    -- Pokemon's B press.
    emu:setBreakpoint(function()
        if not battleStarted or cancelSeen then return end
        if emu:read8(S.gBattleCommunication + 2) ~= STATE_WAIT_ACTION_CHOSEN then return end
        if emu:read32(S.gBattleControllerExecFlags) ~= 0 then return end
        if emu:read8(S.gBattleBufferB + 2 * 0x200 + 1) ~= B_ACTION_CANCEL_PARTNER then return end
        cancelSeen = true
        log("precancel", chosenMove(0))
        if scenario.link then setLinkFlag(true) end
    end, S.HandleTurnActionSelectionState)

    emu:setBreakpoint(function()
        if not battleStarted or not within(emu:readRegister("lr") & ~1, CFG.sites.HandleTurnActionSelectionState) then
            return
        end
        log("cancel", chosenMove(0), linkFlag())
        if scenario.link then setLinkFlag(false) end
    end, S.BtlController_EmitEndBounceEffect)

    emu:setBreakpoint(function()
        if not battleStarted then return end
        log("order", emu:read8(S.gChosenActionByBattler), emu:read8(S.gChosenActionByBattler + 2),
            chosenMove(0), chosenMove(2))
    end, S.SetActionsAndBattlersTurnOrder)

    emu:setBreakpoint(function()
        if battleStarted and emu:readRegister("r0") == S.BattleScript_FocusPunchSetUp then
            log("setup", emu:read8(S.gBattlerAttacker))
        end
    end, S.BattleScriptExecute)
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
local function patchTrainer()
    for i = 1, 2 do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        -- Only the left foe ever attacks.
        local move = i == 1 and scenario.foeMove or SPLASH
        emu:write16(at, 0)
        emu:write16(at + 2, 70)
        emu:write16(at + 4, SLOWBRO)
        for slot = 0, 3 do emu:write16(at + 6 + 2 * slot, move) end
    end
    local entry = S.gTrainers + TRAINER_SIZE * TRAINER_TWINS_ELI_ANNE
    local function patch(offset, value)
        emu.memory.cart0:write8(entry - 0x08000000 + offset, value)
        assert(emu:read8(entry + offset) == value, "trainer patch did not take")
    end
    assert(emu:read8(entry + 0x18) == 1, "not a double battle trainer")
    patch(0x00, 1) -- F_TRAINER_PARTY_CUSTOM_MOVESET
    patch(0x20, 2) -- partySize
    for i = 0, 3 do patch(0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
end

local function startBattle()
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    local party = {{MACHAMP, 40, LEFT_MOVES}, {SNORLAX, 40, RIGHT_MOVES}, {RATTATA, 30, {SPLASH}}}
    for _, member in ipairs(party) do call("ScriptGiveMon", member[1], member[2], 0) end
    for slot, member in ipairs(party) do
        for i = 1, 4 do
            call("SetMonMoveSlot", S.gPlayerParty + (slot - 1) * 100, member[3][i] or 0, i - 1)
        end
    end
    call("AddBagItem", ITEM_X_ATTACK, 1)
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

-- B advances any message that waits for a button. It is never pressed while an
-- action menu is up, where it would go back to the left Pokemon.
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

local function chooseAction(battler, action)
    toActionMenu(battler)
    press(LEFT) press(UP)
    if action == 1 then press(RIGHT) end
    if action == 2 then press(DOWN) end
    press(A, 10)
end

local function chooseMove(battler, choice)
    chooseAction(battler, 0)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    if choice.slot == 1 then press(RIGHT) end
    if choice.slot == 2 then press(DOWN) end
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

-- Send in the bench Pokemon, party slot 2.
local function chooseSwitch(battler)
    chooseAction(battler, 2)
    waitFor("party menu", 600, function() return not isCb2("BattleMainCB2") end)
    wait(90)
    for _ = 1, 8 do
        if emu:read8(S.gPartyMenu + PARTY_SLOT_ID) == 2 then break end
        press(DOWN)
    end
    assert(emu:read8(S.gPartyMenu + PARTY_SLOT_ID) == 2, "could not reach the bench Pokemon")
    press(A, 40) -- its submenu
    press(A, 40) -- SHIFT
    waitFor("return from party menu", 600, function() return isCb2("BattleMainCB2") end)
end

-- Use the X Attack, the only item in the Bag.
local function chooseItem(battler)
    chooseAction(battler, 1)
    waitFor("Bag", 600, function() return not isCb2("BattleMainCB2") end)
    wait(90)
    for _ = 1, 8 do
        if isCb2("BattleMainCB2") then return end
        press(A, 90)
    end
    waitFor("return from Bag", 600, function() return isCb2("BattleMainCB2") end)
end

local function choose(battler, choice)
    if choice.switch then chooseSwitch(battler)
    elseif choice.item then chooseItem(battler)
    else chooseMove(battler, choice) end
end

local function turnMenu()
    toActionMenu(0)
    log("menu", hp(0), hp(1), hp(2), hp(3), emu:read16(mon(0, 0)), emu:read16(mon(2, 0)),
        emu:read8(mon(0, STAT_ATK_STAGE)),
        (emu:read32(mon(0, STATUS2)) & STATUS2_RAGE) ~= 0 and 1 or 0,
        call("CheckBagHasItem", ITEM_X_ATTACK, 1) & 0xFF)
end

local function playScenario()
    startBattle()
    turnMenu()
    if scenario.rageFirst then
        choose(0, rage)
        choose(2, splash)
        turnMenu()
    end
    if scenario.cancel then
        choose(0, scenario.cancel)
        toActionMenu(2)
        press(B, 10)
        waitFor("the left Pokemon's menu", 300, function() return awaitingAction(0) end)
    end
    choose(0, scenario.left)
    choose(2, scenario.right)
    wait(30)
    turnMenu()
    shot("menu-after-turn")
    choose(0, splash)
    choose(2, splash)
    wait(30)
    turnMenu()
    log("continued", 1)
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    setBreakpoints()
    local state = emu:saveStateBuffer()
    assert(state and #state > 0, "no savestate")
    for _, name in ipairs(CFG.scenarios) do
        battleStarted = false
        assert(emu:loadStateBuffer(state), "savestate did not load")
        scenario = assert(SCENARIOS[name], "unknown scenario " .. name)
        scenario.foeMove = scenario.foeMove or SPLASH
        CFG.current, lastMessage, focusShotAt, cancelSeen = name, "", nil, false
        log("scenario", name)
        wait(10)
        playScenario()
    end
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
