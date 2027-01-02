-- Ability Cure on trainer, doubles and forced-switch routes. battle.py prepends a
-- CFG table holding the whole scenario, symbols, opcodes and paths, so the case
-- definitions live in one place.
--
-- Setup calls game functions and writes party data, confusion and a ROM copy of
-- one trainer entry in emulator memory. A few rolls are set: a confused user acts,
-- a frozen user stays frozen and the doubles AI aims where the case says. The battle then runs through its ordinary
-- menus. The same inputs run on every ROM; battle.py judges the log.
--
-- Records, one per line. "mons" is battler,species,status1,status2,ability,item,
-- hp,partyIndex for each battler, joined by ";".
--   msg|frame|text
--   lead|mons                              first TryDoEventsBeforeFirstTurn
--   switchin|script|opcode|battler|species|ability|status1|status2|hp|item|partyIndex
--                                          every Cmd_switchineffects call
--   cure|script|opcode|battler|species|ability|status1|status2|partyIndex|callback
--                                          as the cure script prints its message
--   move|mover|mons|rng                    as HandleAction_UseMove starts
--   menu|mons|party|rng                    each time the player is asked to act
--   rand|caller                            each Random() call made by game logic
--   tick|count                             Random() calls from VBlank so far, before
--                                          each move and menu record
--   unaccounted|expected|found             the RNG state changed other than by a
--                                          Random() call seen here
--   forced|what|value                      a roll or state this script set
--   prompt|answer|script                   a Yes/No box answered
--   picked|slot                            a party menu choice
--   cursor|site|flag|before|after          each cure helper call in a link case
--   end|where|outcome|party
-- "party" is status:hp:item for the player's six slots, then the foe's six.

local MAILBOX, STUB, PARTY = 0x0203FC00, 0x0203FD00, 0x0203FE00 -- unused top of EWRAM
local A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128
local S, C = CFG.sym, CFG.case

local MON_DATA_HELD, MON_DATA_ABILITY_NUM, MON_DATA_STATUS, MON_DATA_HP = 12, 46, 55, 57
local FLAG_SYS_POKEMON_GET = 0x828
local BATTLE_TYPE_LINK = 1 << 1
local MON_SIZE, BATTLE_MON_SIZE = 100, 0x58
local TRAINER_SIZE, TRAINER_MON_SIZE = 0x28, 16
local B_SCRIPTING_BATTLER = 0x17
local SETUP_SEED, BATTLE_SEED, MENU_SEED = 0x5EED0001, 0x1234ABCD, 0x2468ACE1

local out = assert(io.open(CFG.log, "w"))
local function log(...)
    local fields = {...}
    for i, value in ipairs(fields) do fields[i] = tostring(value) end
    out:write(table.concat(fields, "|"), "\n")
    out:flush()
end

local frame = 0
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
-- Reading the battle
---------------------------------------------------------------------------
local PUNCTUATION = {[0x00] = " ", [0xAB] = "!", [0xAC] = "?", [0xAD] = ".", [0xAE] = "-",
                     [0xB4] = "'", [0xB8] = ",", [0x1B] = "e", [0xFE] = " ", [0xFA] = " ", [0xFB] = " "}

local function message()
    local text = {}
    for i = 0, 159 do
        local c = emu:read8(S.gDisplayedStringBattle + i)
        if c == 0xFF then break end
        if c >= 0xBB and c <= 0xD4 then text[#text + 1] = string.char(65 + c - 0xBB)
        elseif c >= 0xD5 and c <= 0xEE then text[#text + 1] = string.char(97 + c - 0xD5)
        elseif c >= 0xA1 and c <= 0xAA then text[#text + 1] = string.char(48 + c - 0xA1)
        else text[#text + 1] = PUNCTUATION[c] or "" end
    end
    return table.concat(text)
end

local battleStarted, lastMessage = false, ""
local function watchMessages()
    if not battleStarted or not isCb2("BattleMainCB2") then return end
    local text = message()
    if text ~= lastMessage then
        lastMessage = text
        log("msg", frame, text)
    end
end

local function mon(battler) return S.gBattleMons + BATTLE_MON_SIZE * battler end
local function hp(battler) return emu:read16(mon(battler) + 0x28) end
local function partyIndex(battler) return emu:read16(S.gBattlerPartyIndexes + 2 * battler) end
local function battlers() return C.double and 4 or 2 end

local function mons()
    local all = {}
    for battler = 0, battlers() - 1 do
        local at = mon(battler)
        all[#all + 1] = table.concat({battler, emu:read16(at), emu:read32(at + 0x4C), emu:read32(at + 0x50),
                                      emu:read8(at + 0x20), emu:read16(at + 0x2E), hp(battler),
                                      partyIndex(battler)}, ",")
    end
    return table.concat(all, ";")
end

-- Read straight from the unencrypted party fields; held items are not, so the
-- item column comes from the battler records instead.
local function parties()
    local all = {}
    for _, base in ipairs({S.gPlayerParty, S.gEnemyParty}) do
        for slot = 0, 5 do
            local at = base + MON_SIZE * slot
            all[#all + 1] = emu:read32(at + 80) .. ":" .. emu:read16(at + 86)
        end
    end
    return table.concat(all, ",")
end

local function rng() return string.format("%08x", emu:read32(S.gRngValue)) end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function setLinkFlag(on)
    local flags = emu:read32(S.gBattleTypeFlags)
    emu:write32(S.gBattleTypeFlags, on and (flags | BATTLE_TYPE_LINK) or (flags & ~BATTLE_TYPE_LINK))
end

local function within(address, range) return address >= range[1] and address < range[2] end

local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local MARKER = 0x0BADC0DE
local pending
local function watchCursor()
    local outer = {}
    for _, address in ipairs(CFG.returns) do outer[address] = true end
    for _, helper in ipairs(CFG.helpers) do
        emu:setBreakpoint(function()
            local site = emu:readRegister("lr") & ~1
            if not battleStarted or not outer[site] then return end
            local flag = (emu:read32(S.gBattleTypeFlags) & BATTLE_TYPE_LINK) ~= 0 and 1 or 0
            pending = {site = site, flag = flag, before = emu:read32(S.gBattlescriptCurrInstr)}
            emu:write32(S.gBattlescriptCurrInstr, MARKER)
        end, helper)
    end
    for _, address in ipairs(CFG.returns) do
        emu:setBreakpoint(function()
            if not pending or pending.site ~= address then return end
            local after = emu:read32(S.gBattlescriptCurrInstr)
            log("cursor", string.format("%08x", address), pending.flag,
                string.format("%08x", pending.before), string.format("%08x", after))
            if after == MARKER then emu:write32(S.gBattlescriptCurrInstr, pending.before) end
            pending = nil
        end, address)
    end
end

local function script() return emu:read32(S.gBattlescriptCurrInstr) end

-- Which battler a script's battler argument names, for the values switch-in
-- scripts use.
local function argBattler(arg)
    if arg == 0 then return emu:read8(S.gBattlerTarget) end
    if arg == 1 then return emu:read8(S.gBattlerAttacker) end
    if arg == 3 then return emu:read8(S.gBattlerFainted) end
    error("unexpected switch-in battler argument " .. arg)
end

local patchedFoes, sawLead = false, false
-- Every advance of the RNG after the battle seed is one Random() call, so the
-- state at any point is accounted for by the calls counted here.
local vblanks, expected = 0, BATTLE_SEED
local function checkRng()
    local state = emu:read32(S.gRngValue)
    if state ~= expected then
        log("unaccounted", string.format("%08x", expected), string.format("%08x", state))
        expected = state
    end
end
local function tick()
    checkRng()
    log("tick", vblanks)
end
local function setBreakpoints()
    emu:setBreakpoint(function()
        if not battleStarted then return end
        local caller = emu:readRegister("lr") & ~1
        checkRng()
        local function advanced() expected = (emu:read32(S.gRngValue) * 1103515245 + 24691) & 0xFFFFFFFF end
        for _, range in ipairs(CFG.vblank) do
            if within(caller, range) then
                vblanks = vblanks + 1
                advanced()
                return
            end
        end
        log("rand", string.format("%08x", caller))
        -- A confused user acts normally instead of hitting itself.
        if within(caller, CFG.sites.AtkCanceller_UnableToUseMove) then
            local attacker = emu:read8(S.gBattlerAttacker)
            if emu:read32(mon(attacker) + 0x50) & 7 ~= 0 then
                force(1)
                log("forced", "confusion", attacker)
            end
            -- A frozen user stays frozen, so that only an Ability thaws it.
            if emu:read32(mon(attacker) + 0x4C) & 0x20 ~= 0 then
                force(1)
                log("forced", "frozen", attacker)
            end
        end
        -- The doubles AI aims at the player's battler the case names.
        if C.aim and within(caller, CFG.sites.BattleAI_SetupAIData) then
            force(C.aim)
            log("forced", "aim", C.aim)
        end
        advanced()
    end, S.Random)

    emu:setBreakpoint(function()
        if not battleStarted then return end
        if C.link then setLinkFlag(false) end
        local turn = emu:read8(S.gCurrentTurnActionNumber)
        tick()
        log("move", emu:read8(S.gBattlerByTurnOrder + turn), mons(), rng())
    end, S.HandleAction_UseMove)

    emu:setBreakpoint(function()
        if not battleStarted then return end
        local at = script()
        local battler = argBattler(emu:read8(at + 1))
        local m = mon(battler)
        log("switchin", string.format("%08x", at), emu:read8(at), battler, emu:read16(m), emu:read8(m + 0x20),
            emu:read32(m + 0x4C), emu:read32(m + 0x50), hp(battler), emu:read16(m + 0x2E), partyIndex(battler))
    end, S.Cmd_switchineffects)

    -- The cure script's first command. The script it returns to is on top of the
    -- battle script stack, which names the transition that cured.
    emu:setBreakpoint(function()
        if not battleStarted or script() ~= S.BattleScript_AbilityCuredStatus
           or emu:read32(S.gBattleControllerExecFlags) ~= 0 then return end
        local resources = emu:read32(S.gBattleResources)
        local stack, callbacks = emu:read32(resources + 8), emu:read32(resources + 12)
        local size, count = emu:read8(stack + 32), emu:read8(callbacks + 32)
        local back = emu:read32(stack + 4 * (size - 1))
        local callback = count > 0 and emu:read32(callbacks + 4 * (count - 1)) or 0
        local battler = emu:read8(S.gBattleScripting + B_SCRIPTING_BATTLER)
        local m = mon(battler)
        log("cure", string.format("%08x", back), emu:read8(back), battler, emu:read16(m), emu:read8(m + 0x20),
            emu:read32(m + 0x4C), emu:read32(m + 0x50), partyIndex(battler), string.format("%08x", callback))
    end, S.Cmd_printstring)

    emu:setBreakpoint(function()
        if sawLead or not battleStarted then return end
        sawLead = true
        log("lead", mons())
    end, S.TryDoEventsBeforeFirstTurn)

    -- A trainer's party is built after StartTrainerBattle, so its status and HP
    -- are set here, before the battle copies it.
    if C.trainer then
        emu:setBreakpoint(function()
            if patchedFoes or not battleStarted then return end
            patchedFoes = true
            for slot, foe in ipairs(C.foes) do
                local at = S.gEnemyParty + MON_SIZE * (slot - 1)
                if foe.status then emu:write32(at + 80, foe.status) end
                if foe.hp then emu:write16(at + 86, foe.hp) end
            end
            log("forced", "foeparty", #C.foes)
        end, S.BattleIntroGetMonsData)
    end

    if C.link then
        watchCursor()
        local function arm()
            if battleStarted and emu:read32(S.gBattleControllerExecFlags) == 0 then setLinkFlag(true) end
        end
        local function disarm() if battleStarted then setLinkFlag(false) end end
        for _, name in ipairs({"TryDoEventsBeforeFirstTurn", "Cmd_switchineffects", "HandleFaintedMonActions"}) do
            emu:setBreakpoint(arm, S[name])
        end
        for _, name in ipairs({"PrepareBufferDataTransfer", "HandleTurnActionSelectionState"}) do
            emu:setBreakpoint(disarm, S[name])
        end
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

local scratch
local function set(at, field, value)
    emu:write32(scratch, value)
    call("SetMonData", at, field, scratch)
end

local function newGame()
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
    scratch = call("Alloc", 0x40)
end

local function patchRom(address, value)
    emu.memory.cart0:write8(address - 0x08000000, value)
    assert(emu:read8(address) == value, "ROM patch did not take")
end

-- One trainer entry, changed only in the emulator's copy of the ROM.
local function patchTrainer()
    for i, foe in ipairs(C.foes) do
        local at = PARTY + (i - 1) * TRAINER_MON_SIZE
        emu:write16(at, 0)
        emu:write16(at + 2, foe.level)
        emu:write16(at + 4, foe.species)
        emu:write16(at + 6, foe.held or 0)
        for move = 1, 4 do emu:write16(at + 6 + 2 * move, foe.moves[move] or 0) end
    end
    local entry = S.gTrainers + TRAINER_SIZE * C.trainer
    assert(emu:read8(entry + 0x18) == (C.double and 1 or 0), "wrong trainer format")
    patchRom(entry, 3) -- custom moves and held items
    patchRom(entry + 0x20, #C.foes)
    for i = 0, 3 do patchRom(entry + 0x24 + i, (PARTY >> (8 * i)) & 0xFF) end
    emu:write16(S.gTrainerBattleOpponent_A, C.trainer)
end

local function startBattle()
    if C.set then -- no "change Pokemon?" prompt
        local options = emu:read32(S.gSaveBlock2Ptr) + 0x14
        emu:write16(options, emu:read16(options) | (1 << 9))
    end
    emu:write32(S.gRngValue, SETUP_SEED) -- same personalities and IVs on every ROM
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    for slot, member in ipairs(C.party) do
        call("ScriptGiveMon", member.species, member.level, member.held or 0)
        local at = S.gPlayerParty + MON_SIZE * (slot - 1)
        for i = 1, 4 do call("SetMonMoveSlot", at, member.moves[i] or 0, i - 1) end
        set(at, MON_DATA_ABILITY_NUM, member.abilityNum or 0)
        if member.status then set(at, MON_DATA_STATUS, member.status) end
        if member.hp then set(at, MON_DATA_HP, member.hp) end
    end
    if C.trainer then
        patchTrainer()
        emu:write32(S.gRngValue, BATTLE_SEED)
        battleStarted = true
        call("StartTrainerBattle")
    else
        local foe = C.foes[1]
        call("CreateScriptedWildMon", foe.species, foe.level, 0)
        for i = 1, 4 do call("SetMonMoveSlot", S.gEnemyParty, foe.moves[i] or 0, i - 1) end
        set(S.gEnemyParty, MON_DATA_ABILITY_NUM, 0)
        if foe.status then set(S.gEnemyParty, MON_DATA_STATUS, foe.status) end
        if foe.hp then set(S.gEnemyParty, MON_DATA_HP, foe.hp) end
        emu:write32(S.gRngValue, BATTLE_SEED)
        battleStarted = true
        call("StartScriptedWildBattle")
    end
    waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
end

---------------------------------------------------------------------------
-- Play, through the ordinary menus
---------------------------------------------------------------------------
local function controller(battler, name)
    return emu:read32(S.gBattlerControllerFuncs + 4 * battler) == S[name] + 1
end

local function awaiting(battler)
    return isCb2("BattleMainCB2") and controller(battler, "HandleInputChooseAction")
end

local function yesNoUp()
    local at = script()
    return isCb2("BattleMainCB2") and at >= 0x08000000 and at < 0x0A000000
        and emu:read8(at) == CFG.yesnobox and emu:read8(S.gBattleCommunication) == 1
end

-- Move the party menu cursor to a position on screen and take that Pokemon.
local function pick(position)
    waitFor("party menu", 900, function() return isCb2("CB2_UpdatePartyMenu") end)
    wait(90)
    for _ = 1, 8 do
        if emu:read8(S.gPartyMenu + 9) == position then break end
        press(DOWN)
    end
    assert(emu:read8(S.gPartyMenu + 9) == position, "could not move to the party slot")
    log("picked", position)
    press(A, 40) -- actions
    press(A, 10) -- send it out
    waitFor("the battle screen", 900, function() return not isCb2("CB2_UpdatePartyMenu") end)
end

local picks, answers = {}, {}

-- Run on until the player is asked to act or the field is back, answering Yes/No
-- boxes and forced party screens from the case. B only advances messages.
local function advance()
    local idle = 0
    for _ = 1, 20000 do
        if awaiting(0) or (C.double and awaiting(2)) then
            wait(40)
            if awaiting(0) or (C.double and awaiting(2)) then return "menu" end
        elseif isCb2("CB2_Overworld") then
            return "field"
        elseif isCb2("CB2_UpdatePartyMenu") then
            shot("party-screen")
            pick(assert(table.remove(picks, 1), "unplanned party screen"))
            idle = 0
        elseif yesNoUp() then
            wait(30)
            local answer = assert(table.remove(answers, 1), "unplanned Yes/No box: " .. lastMessage)
            shot("yesno")
            log("prompt", answer, string.format("%08x", script()))
            press(answer == "yes" and A or B, 30)
            idle = 0
        else
            idle = idle + 1
            if idle % 60 == 0 then press(B, 1) end
            coroutine.yield()
        end
    end
    shot("stuck")
    error("battle stopped advancing; last message: " .. lastMessage)
end

local function chooseMove(battler, slot, target)
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function() return controller(battler, "HandleInputChooseMove") end)
    press(LEFT) press(UP)
    if slot == 1 or slot == 3 then press(RIGHT) end
    if slot >= 2 then press(DOWN) end
    press(A, 10)
    if not target then return end
    waitFor("target menu", 300, function() return controller(battler, "HandleInputChooseTarget") end)
    for _ = 1, 6 do
        if emu:read8(S.gMultiUsePlayerCursor) == target then break end
        press(RIGHT)
    end
    assert(emu:read8(S.gMultiUsePlayerCursor) == target, "could not select the target")
    press(A, 10)
end

-- An action is {move = slot, target = battler}, {switch = position} or
-- {pass = slot, position = position}. "confuse" first sets confusion.
local function act(battler, action)
    if action.confuse then
        emu:write32(mon(battler) + 0x50, emu:read32(mon(battler) + 0x50) | 4)
        log("forced", "confused", battler)
    end
    if action.switch then
        press(LEFT) press(UP) press(DOWN) press(A)
        pick(action.switch)
    elseif action.pass then
        table.insert(picks, 1, action.position) -- the move opens the party screen
        chooseMove(battler, action.pass, nil)
    else
        chooseMove(battler, action.move, action.target)
    end
end

local function turn(actions)
    for _, answer in ipairs(actions.answers or {}) do answers[#answers + 1] = answer end
    for _, position in ipairs(actions.picks or {}) do picks[#picks + 1] = position end
    local first = true
    for _, battler in ipairs({0, 2}) do
        local action = actions[battler]
        if action then
            if not first then
                waitFor("battler " .. battler .. "'s menu", 900, function() return awaiting(battler) end)
                wait(40)
            end
            first = false
            act(battler, action)
        end
    end
    wait(30)
end

local function menu(index)
    tick()
    -- The two ROMs need not take the same number of frames, and every frame
    -- advances the RNG. Both start each turn from the same state.
    emu:write32(S.gRngValue, MENU_SEED + index)
    expected = MENU_SEED + index
    log("forced", "rng", expected)
    log("menu", mons(), parties(), rng())
    shot("menu" .. index)
end

local function play()
    local where = advance()
    assert(where == "menu", "no first menu")
    menu(1)
    for index, actions in ipairs(C.turns) do
        turn(actions)
        where = advance()
        if where == "field" then break end
        menu(index + 1)
    end
    assert(#answers == 0, "a planned Yes/No box never appeared")
    assert(#picks == 0, "a planned party screen never appeared")
    if where == "field" then wait(120) end
    log("end", where, emu:read8(S.gBattleOutcome), parties())
    shot("end")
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
log("started", "1")
callbacks:add("frame", function()
    if finished then return end
    frame = frame + 1
    watchMessages()
    local ok, err = coroutine.resume(main)
    if not ok then log("error", tostring(err)) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        battleStarted = false -- the breakpoints stay set; nothing may follow "done"
        log("done", "1")
    end
end)
