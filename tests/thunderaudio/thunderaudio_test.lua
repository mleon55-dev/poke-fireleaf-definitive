-- Stuck battle sound effects, autorun inside mGBA 0.11. run.py prepends a CFG
-- table (move, symbols, stub bytes, log and screenshot folder).
--
-- Only setup (new game, party, wild battle, or the bicycle and warp) and the
-- final audio probes call game functions. The battle runs through its normal
-- menus and move animation. With CFG.fade the player instead presses SELECT to
-- mount the registered bicycle and rides across a map border, so the game calls
-- FadeInNewBGM itself.
--
-- A sound channel is "orphaned" when it is still playing, has not been told to
-- stop, and no music track's channel list holds it. Nothing can ever end such a
-- note; with a looped sample it sounds until the console is reset.
--
-- With CFG.inject = n, the n-th time m4aMPlayImmInit is about to clear a track
-- during the first move (with CFG.fade, the n-th music track of crossing
-- CFG.turn), the main thread is held there until one VBlank interrupt has run.
-- With CFG.inject = 0 the game is left alone.
--
-- Records, one per line:
--   imm|turn|n|vcount|player|track|songHeader|injected
--   orphan|frame|turn|channel|wav|looped       first sighting of each
--   snap|label|orphans|looped|se1busy|se2busy|bgmclock|psg
--   chan|label|channel|flags|envelope|right|left|wav|looped|pointer
--   held|turn|n|vcount|player|track|lock|vblankCounter
--   resumed|n|vblankCounter
--   fadein|turn|song|speed|calledByMapMusicMain
--   faded|turn|songHeader|status|fadeSpeed|fadeVolume|clockDelta|lock|trackVolumes|pcmPeak
--   field|moved, se|started|ended, pcm|peak

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local SPIN_MAILBOX, SPIN = 0x0203FBF0, 0x0203FE00
local A, B, RIGHT, LEFT, UP, DOWN, START = 1, 2, 16, 32, 64, 128, 8
local S = CFG.sym

local PIKACHU, SNORLAX, SPLASH = 25, 143, 150
local FLAG_SYS_POKEMON_GET = 0x828
local SE_SELECT = 5
local BATTLE_MON_SIZE, HP = 0x58, 0x28
local TRACK_CHAN, CHANNEL_SIZE, CHANNEL_NEXT = 0x20, 0x40, 0x34
local ITEM_BICYCLE, MAP_GROUP_TOWNS, LAVENDER, ROUTE8 = 360, 3, 4, 26
local SF_ON, SF_STOP = 0xC7, 0x40
local SETUP_SEED, BATTLE_SEED = 0x5EED0001, 0x1234ABCD

local out = assert(io.open(CFG.log, "w"))
local function log(...)
    local fields = {...}
    for i, v in ipairs(fields) do fields[i] = tostring(v) end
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

local function cb2() return emu:read32(S.gMain + 4) end
local function isCb2(name) return cb2() == S[name] + 1 end

---------------------------------------------------------------------------
-- Sound engine state
---------------------------------------------------------------------------
local PLAYERS = {
    {"BGM", "gMPlayTrack_BGM", 10}, {"SE1", "gMPlayTrack_SE1", 3},
    {"SE2", "gMPlayTrack_SE2", 9}, {"SE3", "gMPlayTrack_SE3", 1},
    {"CRY", "gPokemonCryTracks", 4},
}

-- Every channel that some track's list holds.
local function ownedChannels()
    local owned = {}
    for _, player in ipairs(PLAYERS) do
        for i = 0, player[3] - 1 do
            local chan = emu:read32(S[player[2]] + 0x50 * i + TRACK_CHAN)
            for _ = 1, 20 do
                if chan == 0 then break end
                owned[chan] = true
                chan = emu:read32(chan + CHANNEL_NEXT)
            end
        end
    end
    return owned
end

local function channelInfo(index)
    local base
    if index < 12 then
        base = S.gSoundInfo + 0x50 + CHANNEL_SIZE * index
    else
        base = emu:read32(S.gSoundInfo + 0x1C) + CHANNEL_SIZE * (index - 12)
    end
    local info = {index = index, base = base, flags = emu:read8(base), envelope = emu:read8(base + 9),
                  right = emu:read8(base + 2), left = emu:read8(base + 3), wav = 0, looped = 0, pointer = 0}
    if index < 12 then
        info.wav = emu:read32(base + 0x24)
        info.pointer = emu:read32(base + 0x28)
        if info.wav >= 0x08000000 then
            info.looped = (emu:read16(info.wav + 2) & 0xC000) ~= 0 and 1 or 0
        end
    end
    return info
end

local function orphans()
    local owned, found = ownedChannels(), {}
    local maxChans = emu:read8(S.gSoundInfo + 6)
    for index = 0, 15 do
        if index < maxChans or index >= 12 then
            local info = channelInfo(index)
            if (info.flags & SF_ON) ~= 0 and (info.flags & SF_STOP) == 0 and not owned[info.base] then
                found[#found + 1] = info
            end
        end
    end
    return found
end

local turn, seen = 0, {}
-- A note can be between lists for part of an update, so an orphan is reported
-- only once it has lasted three frames.
local function watchOrphans()
    local now = {}
    for _, info in ipairs(orphans()) do
        local key = info.index .. ":" .. info.wav
        now[key] = (seen[key] or 0) + 1
        if now[key] == 3 then log("orphan", frame, turn, info.index, string.format("%08x", info.wav), info.looped) end
    end
    seen = now
end

local function busy(info) return (emu:read32(info + 4) & 0xFFFF) ~= 0 and (emu:read32(info + 4) >> 31) == 0 end

-- Bit n is set when tone generator n+1 is running with a nonzero volume and is
-- routed to a speaker. The sampled output (pcm) does not include these.
local function psgSounding()
    local volume = {emu:read8(0x04000063) >> 4, emu:read8(0x04000069) >> 4,
                    (emu:read8(0x04000073) >> 5) & 7, emu:read8(0x04000079) >> 4}
    local routed, running, mask = emu:read8(0x04000081), emu:read8(0x04000084), 0
    for i = 0, 3 do
        if volume[i + 1] > 0 and (routed & (0x11 << i)) ~= 0 and (running & (1 << i)) ~= 0 then mask = mask | (1 << i) end
    end
    return mask
end

local function snapshot(label)
    local found, looped = orphans(), 0
    for _, info in ipairs(found) do
        looped = looped + info.looped
        log("chan", label, info.index, info.flags, info.envelope, info.right, info.left,
            string.format("%08x", info.wav), info.looped, string.format("%08x", info.pointer))
    end
    log("snap", label, #found, looped, busy(S.gMPlayInfo_SE1) and 1 or 0, busy(S.gMPlayInfo_SE2) and 1 or 0,
        emu:read32(S.gMPlayInfo_BGM + 0xC), psgSounding())
end

---------------------------------------------------------------------------
-- Breakpoints
---------------------------------------------------------------------------
local function within(address, range) return address >= range[1] and address < range[2] end

local function force(value)
    emu:write32(S.gRngValue, (((value << 16) - 24691) * CFG.inverse) & 0xFFFFFFFF)
end

local calls, resuming = 0, false

local function setBreakpoints()
    -- Every move hits, does not crit and has no added effect, on every build.
    emu:setBreakpoint(function()
        local caller = emu:readRegister("lr") & ~1
        local sites = CFG.sites
        if within(caller, sites.Cmd_critcalc) then force(1)
        elseif within(caller, sites.Cmd_accuracycheck) then force(0)
        elseif within(caller, sites.Cmd_adjustnormaldamage) then force(0)
        elseif within(caller, sites.Cmd_seteffectwithchance) then force(99)
        end
    end, S.Random)

    -- About to run Clear64byte(track) inside m4aMPlayImmInit: r0 is the track,
    -- which still has its start flag set.
    emu:setBreakpoint(function()
        if resuming then
            resuming = false
            log("resumed", calls, emu:read32(S.gMain + 0x24))
            return
        end
        if turn == 0 then return end
        local track = emu:readRegister("r0")
        local player, info = "?", 0
        for _, p in ipairs(PLAYERS) do
            if track >= S[p[2]] and track < S[p[2]] + 0x50 * p[3] then
                player, info = p[1], S["gMPlayInfo_" .. p[1]]
            end
        end
        if CFG.fade and player ~= "BGM" then return end
        calls = calls + 1
        local inject = turn == CFG.turn and calls == CFG.inject
        log("imm", turn, calls, emu:read8(0x04000006), player, (track - S["gMPlayTrack_" .. player]) // 0x50,
            string.format("%08x", emu:read32(info)), inject and 1 or 0)
        if inject then
            log("held", turn, calls, emu:read8(0x04000006), player, (track - S["gMPlayTrack_" .. player]) // 0x50,
                string.format("%08x", emu:read32(info + 0x34)), emu:read32(S.gMain + 0x24))
            emu:write32(SPIN_MAILBOX, CFG.clear + 1)
            emu:write32(SPIN_MAILBOX + 4, S.gMain + 0x24)
            resuming = true
            emu:writeRegister("pc", SPIN)
        end
    end, CFG.clear)

    if not CFG.fade then return end
    emu:setBreakpoint(function()
        local caller = emu:readRegister("lr") & ~1
        calls = 0
        log("fadein", turn, emu:readRegister("r0"), emu:readRegister("r1") & 0xFF,
            within(caller, {S.MapMusicMain, S.MapMusicMainEnd}) and 1 or 0)
    end, S.FadeInNewBGM)
end

---------------------------------------------------------------------------
-- Setup and battle menus
---------------------------------------------------------------------------
local function waitFor(what, limit, predicate)
    for _ = 1, limit do
        if predicate() then return end
        coroutine.yield()
    end
    emu:screenshot(CFG.dir .. "/timeout.png")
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
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
end

local function startBattle()
    local options = emu:read32(S.gSaveBlock2Ptr) + 0x14
    local word = emu:read16(options)
    emu:write16(options, CFG.anims and (word & ~0x400) or (word | 0x400))
    emu:write32(S.gRngValue, SETUP_SEED)
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ZeroPlayerPartyMons")
    call("ScriptGiveMon", PIKACHU, 30)
    call("SetMonMoveSlot", S.gPlayerParty, CFG.move, 0)
    call("CreateScriptedWildMon", SNORLAX, 70, 0)
    for i = 0, 3 do call("SetMonMoveSlot", S.gEnemyParty, SPLASH, i) end
    emu:write32(S.gRngValue, BATTLE_SEED)
    call("StartScriptedWildBattle")
    waitFor("battle", 2000, function() return isCb2("BattleMainCB2") end)
end

local function awaitingAction()
    return isCb2("BattleMainCB2")
        and emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseAction + 1
end

local function toActionMenu()
    for _ = 1, 100 do
        for _ = 1, 90 do
            if awaitingAction() then wait(30) return end
            coroutine.yield()
        end
        press(B, 1)
    end
    error("battle never asked for an action")
end

local function useMove()
    press(LEFT) press(UP) press(A)
    waitFor("move menu", 300, function()
        return emu:read32(S.gBattlerControllerFuncs) == S.HandleInputChooseMove + 1
    end)
    press(LEFT) press(UP)
    calls = 0
    turn = turn + 1
    local started = frame
    press(A, 10)
    waitFor("move to start", 300, function() return not awaitingAction() end)
    return started
end

---------------------------------------------------------------------------
-- Field checks
---------------------------------------------------------------------------
local function position()
    local save = emu:read32(S.gSaveBlock1Ptr)
    return emu:read16(save) .. "," .. emu:read16(save + 2)
end

local function canWalk()
    local start = position()
    for _, key in ipairs({DOWN, LEFT, RIGHT, UP}) do
        emu:setKeys(key)
        wait(30)
        emu:setKeys(0)
        wait(30)
        if position() ~= start then return true end
    end
    return false
end

local function pcmPeak(frames)
    local peak = 0
    for _ = 1, frames or 30 do
        for i = 0, 3167, 4 do
            local word = emu:read32(S.gSoundInfo + 0x350 + i)
            for shift = 0, 24, 8 do
                local v = (word >> shift) & 0xFF
                if v > 127 then v = 256 - v end
                if v > peak then peak = v end
            end
        end
        wait(1)
    end
    return peak
end

-- Field music, a new sound effect and, after stopping every music player, what
-- can still be heard. Only an orphaned channel can be.
local function finalChecks()
    local clock = emu:read32(S.gMPlayInfo_BGM + 0xC)
    wait(120)
    log("bgm", emu:read32(S.gMPlayInfo_BGM + 0xC) - clock)
    call("m4aSongNumStart", SE_SELECT)
    wait(2) -- the player's status is set by the next sound update
    local played = busy(S.gMPlayInfo_SE1) or busy(S.gMPlayInfo_SE2)
    wait(120)
    local ended = not (busy(S.gMPlayInfo_SE1) or busy(S.gMPlayInfo_SE2))
    log("se", played and 1 or 0, ended and 1 or 0)

    -- A map or battle transition can stop every player like this.
    call("m4aMPlayAllStop")
    wait(180)
    snapshot("silenced")
    log("pcm", pcmPeak())
end

local function mapNumber() return emu:read8(emu:read32(S.gSaveBlock1Ptr) + 5) end

-- Ride until the border is crossed, then let the game fade the old music out
-- and the new map's music in, and record the finished fade.
local function cross(index, key, map)
    local info = S.gMPlayInfo_BGM
    turn, calls = index, 0
    local before = emu:read32(info)
    emu:setKeys(key)
    waitFor("map border", 600, function() return mapNumber() == map end)
    emu:setKeys(0)
    waitFor("new music", 1200, function() return emu:read32(info) ~= before end)
    wait(1)
    waitFor("fade to finish", 600, function() return emu:read16(info + 0x24) == 0 end)
    wait(60)
    local clock = emu:read32(info + 0xC)
    local peak = pcmPeak(300)
    local volumes = {}
    local tracks = S.gMPlayTrack_BGM
    for i = 0, emu:read8(info + 8) - 1 do
        if (emu:read8(tracks + 0x50 * i) & 0x80) ~= 0 then volumes[#volumes + 1] = emu:read8(tracks + 0x50 * i + 0x13) end
    end
    snapshot("crossing" .. index)
    log("faded", index, string.format("%08x", emu:read32(info)), string.format("%08x", emu:read32(info + 4)),
        emu:read16(info + 0x24), emu:read16(info + 0x28), emu:read32(info + 0xC) - clock,
        string.format("%08x", emu:read32(info + 0x34)), table.concat(volumes, ","), peak)
    turn = 0
end

local function fadeScenario()
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("ScriptGiveMon", PIKACHU, 30)
    call("AddBagItem", ITEM_BICYCLE, 1)
    emu:write16(emu:read32(S.gSaveBlock1Ptr) + 0x296, ITEM_BICYCLE) -- registered to SELECT
    call("SetWarpDestination", MAP_GROUP_TOWNS, LAVENDER, 0xFFFFFFFF, 4, 10)
    call("DoWarp")
    waitFor("Lavender Town", 900, function() return isCb2("CB2_Overworld") and mapNumber() == LAVENDER end)
    wait(240)

    local townMusic = emu:read32(S.gMPlayInfo_BGM)
    press(4, 10) -- SELECT
    waitFor("bicycle music", 900, function() return emu:read32(S.gMPlayInfo_BGM) ~= townMusic end)
    wait(120)
    cross(1, LEFT, ROUTE8)
    cross(2, RIGHT, LAVENDER)
    press(4, 60) -- dismount
    wait(120)
    snapshot("field")
    emu:screenshot(CFG.dir .. "/field.png")
    log("field", canWalk() and 1 or 0)
    finalChecks()
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    for i, byte in ipairs(CFG.spin) do emu:write8(SPIN + i - 1, byte) end
    newGame()
    setBreakpoints()
    if CFG.fade then return fadeScenario() end
    startBattle()
    toActionMenu()
    for _ = 1, 2 do
        local started = useMove()
        toActionMenu()
        log("turnframes", turn, frame - started)
        snapshot("menu" .. turn)
    end
    emu:write16(S.gBattleMons + BATTLE_MON_SIZE + HP, 1)
    useMove()
    for _ = 1, 400 do
        if isCb2("CB2_Overworld") then break end
        press(B, 20)
    end
    waitFor("overworld after winning", 3000, function() return isCb2("CB2_Overworld") end)
    turn = 0
    log("outcome", emu:read8(S.gBattleOutcome))
    wait(600)
    snapshot("field")
    emu:screenshot(CFG.dir .. "/field.png")
    log("field", canWalk() and 1 or 0)

    finalChecks()
end)

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    frame = frame + 1
    if turn > 0 or frame % 4 == 0 then watchOrphans() end
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
