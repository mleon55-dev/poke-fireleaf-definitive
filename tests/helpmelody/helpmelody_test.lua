-- Help during an event melody, autorun inside mGBA 0.11. run.py prepends a CFG
-- table (scenario, symbols, stub bytes, maps, log and screenshot folder).
-- Setup calls game functions; Help, the item and the NPCs are driven with
-- button presses. Every frame reads the sound engine, so "sounding" means a
-- sound channel that belongs to that player's tracks is switched on.

local MAILBOX, STUB = 0x0203FC00, 0x0203FD00 -- unused top of EWRAM
local A, B, SELECT, START, RIGHT = 1, 2, 4, 8, 16
local UP, DOWN, R, L = 64, 128, 256, 512
local S = CFG.sym

local MUS_JIGGLYPUFF, MUS_POKE_FLUTE, MUS_OBTAIN_ITEM = 276, 338, CFG.mus_obtain_item
local SE_SELECT = 5
local SPECIES_RATTATA, ITEM_POKE_FLUTE = 19, 350
local FLAG_GOT_POKE_FLUTE, FLAG_SYS_POKEMON_GET = 0x23D, 0x828
local TRACK_SIZE, SE2_TRACKS, BGM_TRACKS = 0x50, 9, 10
local CHAN_SIZE, SOUND_CHANS, CHAN_ON = 0x40, 0x50, 0xC7
local TASK_SIZE, NUM_TASKS = 40, 16

local out = assert(io.open(CFG.log, "w"))
local function log(key, value)
    out:write(key, "=", tostring(value), "\n")
    out:flush()
end
local function event(text)
    out:write("#", text, "\n")
    out:flush()
end

local frame = 0
local observe -- per-frame sampler, set while a melody is being watched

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
local function inBattle() return (emu:read8(S.gMain + 0x439) & 2) ~= 0 end
local function sb1() return emu:read32(S.gSaveBlock1Ptr) end
local function map() return emu:read8(sb1() + 4) + 256 * emu:read8(sb1() + 5) end
local function locked() return emu:read8(S.sLockFieldControls) ~= 0 end
local function inHelp() return emu:read8(S.sInHelpSystem) ~= 0 end

local function check(ok, message)
    if not ok then
        shot("failed")
        error(message)
    end
end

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

---------------------------------------------------------------------------
-- Sound engine state
---------------------------------------------------------------------------
local songNames = {}
local function songName(header)
    if header == 0 then return "none" end
    local name = songNames[header]
    if name then return name end
    for id = 0, CFG.song_count - 1 do
        if emu:read32(S.gSongTable + 8 * id) == header then
            name = CFG.songs[id] or tostring(id)
            break
        end
    end
    name = name or string.format("%08x", header)
    songNames[header] = name
    return name
end

local function headerOf(song) return emu:read32(S.gSongTable + 8 * song) end

-- "playing", "paused" (stopped with tracks left) or "ended".
local function playerState(info)
    local status = emu:read32(info + 4)
    local tracks = status & 0xFFFF
    if (status & 0x80000000) ~= 0 then
        return tracks ~= 0 and "paused" or "ended"
    end
    return tracks ~= 0 and "playing" or "ended"
end

-- Sound channels switched on for one player's tracks (12 DirectSound, 4 CGB).
local function sounding(tracks, count)
    local first, last = tracks, tracks + TRACK_SIZE * count
    local n = 0
    local function probe(chan)
        local track = emu:read32(chan + 44)
        if (emu:read8(chan) & CHAN_ON) ~= 0 and track >= first and track < last then n = n + 1 end
    end
    for i = 0, 11 do probe(S.gSoundInfo + SOUND_CHANS + CHAN_SIZE * i) end
    for i = 0, 3 do probe(S.gCgbChans + CHAN_SIZE * i) end
    return n
end

local function taskActive(name)
    for i = 0, NUM_TASKS - 1 do
        local task = S.gTasks + TASK_SIZE * i
        if emu:read8(task + 4) == 1 and emu:read32(task) == S[name] + 1 then return true end
    end
    return false
end

local function sample()
    local se1 = S.gMPlayInfo_SE1
    local se2 = S.gMPlayInfo_SE2
    local bgm = S.gMPlayInfo_BGM
    return {
        frame = frame,
        help = inHelp(),
        se1song = emu:read32(se1),
        se1 = playerState(se1),
        se2song = emu:read32(se2),
        se2 = playerState(se2),
        se2clock = emu:read32(se2 + 12),
        se2n = sounding(S.gMPlayTrack_SE2, SE2_TRACKS),
        bgmsong = emu:read32(bgm),
        bgm = playerState(bgm),
        bgmn = sounding(S.gMPlayTrack_BGM, BGM_TRACKS),
        bgmvol = emu:read8(S.gMPlayTrack_BGM + 19), -- volX of the first track
        lock = locked(),
        battle = inBattle(),
        counter = emu:read16(S.sFanfareCounter),
    }
end

---------------------------------------------------------------------------
-- Melody watch: a transition log plus totals for one melody
---------------------------------------------------------------------------
local watch

local function startWatch(song)
    watch = {song = headerOf(song), previous = "", start = nil, helpFrames = 0, helpEntries = 0,
        audible = 0, audibleInHelp = 0, audibleAfterHelp = 0, maxClock = 0, lastAudible = nil,
        finished = nil, lost = nil, bgmBack = nil, done = nil, lastClose = nil, wasHelp = false,
        resumed = nil, heard = {}, entryFrames = {}, blips1 = 0, blips2 = 0, clockAtEntry = {}, clockAtExit = {}, bgmHalved = false, bgmMinInHelp = 255}
end

local function observeWatch()
    local w, now = watch, sample()
    local key = string.format("help=%s se2=%s:%s bgm=%s:%s lock=%s battle=%s",
        now.help and 1 or 0, songName(now.se2song), now.se2, songName(now.bgmsong), now.bgm,
        now.lock and 1 or 0, now.battle and 1 or 0)
    if key ~= w.previous then
        event(string.format("f=%d %s se2clock=%d se2notes=%d bgmnotes=%d bgmvol=%d counter=%d",
            now.frame, key, now.se2clock, now.se2n, now.bgmn, now.bgmvol, now.counter))
        w.previous = key
    end

    local melody = now.se2song == w.song
    if not w.start and melody and now.se2 == "playing" then w.start = now.frame end
    if not w.start then return end
    -- Game frame: frames since the start in which the game itself ran.
    local function gameFrame() return now.frame - w.start - w.helpFrames end

    if now.help and not w.wasHelp then
        w.helpEntries = w.helpEntries + 1
        w.entryFrames[#w.entryFrames + 1] = gameFrame()
        w.clockAtEntry[#w.clockAtEntry + 1] = melody and now.se2clock or -1
    elseif w.wasHelp and not now.help then
        w.lastClose = now.frame
        w.clockAtExit[#w.clockAtExit + 1] = melody and now.se2clock or -1
        w.resumed = nil
    end
    w.wasHelp = now.help
    if now.help then
        w.helpFrames = w.helpFrames + 1
        -- Frames in which the Help menu blip is playing, by sound player.
        local blip = headerOf(SE_SELECT)
        if now.se1song == blip and now.se1 == "playing" then w.blips1 = w.blips1 + 1 end
        if now.se2song == blip and now.se2 == "playing" then w.blips2 = w.blips2 + 1 end
    end

    if melody and now.se2n > 0 then
        w.audible = w.audible + 1
        w.lastAudible = gameFrame()
        if not now.help then -- ranges of game frames with melody sound
            local at, span = gameFrame(), w.heard[#w.heard]
            if span and at <= span[2] + 1 then span[2] = at else w.heard[#w.heard + 1] = {at, at} end
        end
        if now.help then w.audibleInHelp = w.audibleInHelp + 1 end
        if w.lastClose and not now.help then
            w.audibleAfterHelp = w.audibleAfterHelp + 1
            w.resumed = w.resumed or (now.frame - w.lastClose)
        end
    end
    if melody then
        w.maxClock = math.max(w.maxClock, now.se2clock)
        if now.se2 == "ended" and not w.finished then w.finished = gameFrame() end
    elseif not w.finished and not w.lost then
        w.lost = gameFrame() -- another sound took SE2 before the melody ended
    end
    if not w.bgmBack and now.bgm == "playing" and now.bgmn > 0 and now.frame > w.start + 2 then
        w.bgmBack = gameFrame()
    end
    if now.help and now.bgm == "playing" then w.bgmMinInHelp = math.min(w.bgmMinInHelp, now.bgmvol) end
end

local function report()
    local w = watch
    check(w.start, "the melody never started")
    log("start_frame", w.start)
    log("help_entries", w.helpEntries)
    log("help_frames", w.helpFrames)
    local spans = {}
    for i, span in ipairs(w.heard) do spans[i] = span[1] .. "-" .. span[2] end
    log("melody_sound_frames", table.concat(spans, ","))
    log("help_entry_frames", table.concat(w.entryFrames, "/"))
    log("blip_frames_se1", w.blips1)
    log("blip_frames_se2", w.blips2)
    log("melody_audible", w.audible)
    log("melody_audible_in_help", w.audibleInHelp)
    log("melody_audible_after_help", w.audibleAfterHelp)
    log("melody_max_clock", w.maxClock)
    log("melody_finished_game_frame", w.finished or "never")
    log("melody_replaced_game_frame", w.lost or "never")
    log("melody_last_audible_game_frame", w.lastAudible or "never")
    log("melody_resume_after_close", w.resumed or "never")
    log("melody_clock_at_entry", table.concat(w.clockAtEntry, "/"))
    log("melody_clock_at_exit", table.concat(w.clockAtExit, "/"))
    log("bgm_back_game_frame", w.bgmBack or "never")
    log("bgm_vol_in_help", w.bgmMinInHelp)
    local now = sample()
    log("end_bgm", songName(now.bgmsong))
    log("end_bgm_state", now.bgm)
    log("end_bgm_vol", now.bgmvol)
    log("end_locked", now.lock and 1 or 0)
    log("end_help", now.help and 1 or 0)
end

---------------------------------------------------------------------------
-- Help, driven with buttons
---------------------------------------------------------------------------
-- Open with L, stay `hold` frames, close with R (the main topic list needs no
-- other button). `nav` presses buttons inside Help first; `intro` answers the
-- first-time welcome with A.
local function help(label, options)
    check(not inHelp(), label .. ": Help already open")
    local hold = options.hold or 60
    press(L, 20)
    check(inHelp(), label .. ": Help did not open")
    shot(label .. "-open")
    if options.intro then press(A, 30) end
    if options.nav then
        press(DOWN, 20)          -- move the cursor
        press(A, 30)             -- open a topic list
        press(DOWN, 20)
        press(A, 30)             -- read an entry
        press(B, 30)             -- back to the list
        press(B, 30)             -- back to the topics
    end
    wait(hold)
    press(R, 20)
    waitFor(label .. " close", 120, function() return not inHelp() end)
    shot(label .. "-closed")
end

---------------------------------------------------------------------------
-- Scenes
---------------------------------------------------------------------------
local function fieldIdle() return isCb2("CB2_Overworld") and not locked() end

local function newGame()
    wait(700)
    for i = 1, 1500 do
        if isCb2("CB2_Overworld") then break end
        press(i % 6 == 0 and START or A, 20)
    end
    waitFor("overworld", 3000, function() return isCb2("CB2_Overworld") end)
    wait(180)
    for _ = 1, 8 do
        if fieldIdle() then break end
        press(B, 40)
    end
    check(fieldIdle(), "new game did not leave the field free")
    call("FlagSet", FLAG_SYS_POKEMON_GET)
    call("FlagSet", FLAG_GOT_POKE_FLUTE)
    call("ZeroPlayerPartyMons")
    call("ScriptGiveMon", SPECIES_RATTATA, 20)
    wait(60)
end

local function warpTo(destination, x, y)
    call("SetWarpDestination", destination % 256, destination // 256, 0xFFFFFFFF, x, y)
    call("DoWarp")
    wait(60)
    waitFor("warp", 1200, function() return map() == destination and fieldIdle() end)
    wait(240) -- map music and popups settle
end

local function sleepParty() emu:write32(S.gPlayerParty + 0x50, 3) end
local function partyStatus() return emu:read32(S.gPlayerParty + 0x50) end

local scene = {}

-- Each scene returns after the melody has started; `finish` sees the event out.
function scene.jigglypuff()
    local where = CFG.maps.pewter
    warpTo(where, 2, 3)
    press(UP, 30)
    startWatch(MUS_JIGGLYPUFF)
    observe = observeWatch
    press(A, 1)
    waitFor("Jigglypuff melody", 600, function() return watch.start ~= nil end)
    return function()
        waitFor("Jigglypuff event end", 3000, function() return not inHelp() and fieldIdle() end)
        local done = frame - watch.start - watch.helpFrames
        wait(180)
        log("event", "released")
        log("event_done_game_frame", done)
    end
end

local function fluteItem(open)
    sleepParty()
    call("AddBagItem", ITEM_POKE_FLUTE, 1)
    warpTo(CFG.maps.pallet, 6, 8)
    startWatch(MUS_POKE_FLUTE)
    observe = observeWatch
    open()
    for _ = 1, 40 do
        if watch.start then break end
        press(A, 10)
    end
    return function()
        waitFor("fanfare over", 2000, function() return not inHelp() and emu:read16(S.sFanfareCounter) == 0 end)
        local done = frame - watch.start - watch.helpFrames
        wait(60)
        for _ = 1, 12 do
            if fieldIdle() then break end
            press(B, 40)
        end
        check(fieldIdle(), "did not get back to the field")
        wait(120)
        log("event", "status:" .. partyStatus())
        log("event_done_game_frame", done)
    end
end

function scene.flute_field()
    return fluteItem(function()
        emu:write16(sb1() + 0x296, ITEM_POKE_FLUTE) -- registered item
        press(SELECT, 30)
    end)
end

function scene.flute_bag()
    return fluteItem(function()
        press(START, 40)
        press(DOWN, 20) -- POKeMON, BAG
        press(A, 60)
        press(RIGHT, 40) -- Key Items pocket
        press(A, 30)     -- the flute
        press(A, 30)     -- USE
    end)
end

function scene.snorlax()
    local where = CFG.maps.route12
    warpTo(where, 14, 69)
    press(DOWN, 30)
    startWatch(MUS_POKE_FLUTE)
    observe = observeWatch
    press(A, 30)
    for _ = 1, 20 do
        if watch.start then break end
        press(A, 12)
    end
    return function()
        waitFor("fanfare over", 2000, function() return not inHelp() and emu:read16(S.sFanfareCounter) == 0 end)
        for _ = 1, 30 do
            if inBattle() then break end
            press(A, 30)
        end
        check(inBattle(), "Snorlax battle never started")
        local done = frame - watch.start - watch.helpFrames
        wait(60)
        shot("battle")
        log("event", "battle")
        log("event_done_game_frame", done)
    end
end

-- A different fanfare on the same player: Help must treat it as before.
function scene.other_fanfare()
    warpTo(CFG.maps.pallet, 6, 8)
    startWatch(MUS_OBTAIN_ITEM)
    observe = observeWatch
    call("PlayFanfare", MUS_OBTAIN_ITEM)
    waitFor("fanfare", 120, function() return watch.start ~= nil end)
    return function()
        waitFor("fanfare over", 2000, function() return not inHelp() and emu:read16(S.sFanfareCounter) == 0 end)
        wait(120)
        log("event", "done")
        log("event_done_game_frame", frame - watch.start - watch.helpFrames)
    end
end

-- When to open Help, counted in frames from the start of the melody.
local plans = {
    none = {},
    once = {{at = 60, hold = 60}},
    long = {{at = 60, hold = 900}},
    late = {{at = 200, hold = 60}},
    twice = {{at = 40, hold = 40}, {at = 90, hold = 40}},
    nav = {{at = 60, hold = 30, nav = true}},
    start = {{at = 1, hold = 60}},
    tail = {{at = 370, hold = 60}}, -- both melodies still sounding
    held = {{at = 320, hold = 60}}, -- the flute's long last note has just started
    after = {{at = 430, hold = 60}}, -- notes over, event still waiting
}

local function melodyRun(sceneName, planName, intro)
    if not intro then
        help("warmup", {intro = true, hold = 30}) -- ordinary Help, outside any melody
    end
    local finish = scene[sceneName]()
    check(watch.start, "melody did not start")
    local previousGame = 0
    for i, step in ipairs(plans[planName]) do
        -- "at" counts game frames from the start, so Help time is excluded.
        waitFor("Help timing", 2000, function() return frame - watch.start - watch.helpFrames >= step.at end)
        help("help" .. i, {hold = step.hold, nav = step.nav, intro = intro and i == 1})
    end
    finish()
    report()
    shot("end")
end

-- Ordinary Help with no melody: map music keeps playing at half volume.
local function ordinary()
    warpTo(CFG.maps.pallet, 6, 8)
    local before = sample()
    log("before_bgm", songName(before.bgmsong))
    log("before_bgm_state", before.bgm)
    log("before_bgm_vol", before.bgmvol)
    log("before_se2", songName(before.se2song) .. ":" .. before.se2)
    for i, step in ipairs({{intro = true}, {nav = true}, {}}) do
        press(L, 20)
        check(inHelp(), "Help did not open")
        if step.intro then press(A, 30) end
        if step.nav then
            press(DOWN, 20) press(A, 30) press(DOWN, 20) press(A, 30) press(B, 30) press(B, 30)
        end
        wait(60)
        local open = sample()
        log("open" .. i .. "_bgm", songName(open.bgmsong) .. ":" .. open.bgm)
        log("open" .. i .. "_bgm_vol", open.bgmvol)
        press(R, 20)
        waitFor("Help close", 120, function() return not inHelp() end)
        wait(90)
        local closed = sample()
        log("closed" .. i .. "_bgm", songName(closed.bgmsong) .. ":" .. closed.bgm)
        log("closed" .. i .. "_bgm_vol", closed.bgmvol)
        log("closed" .. i .. "_bgm_notes", closed.bgmn > 0 and 1 or 0)
        log("closed" .. i .. "_se2", songName(closed.se2song) .. ":" .. closed.se2)
    end
    check(fieldIdle(), "field not free after Help")
    log("event", "done")
end

local main = coroutine.create(function()
    wait(1)
    for i, byte in ipairs(CFG.stub) do emu:write8(STUB + i - 1, byte) end
    newGame()
    if CFG.scene == "ordinary" then
        ordinary()
    else
        melodyRun(CFG.scene, CFG.plan, CFG.intro)
    end
end)

local finished = false
log("started", 1)
callbacks:add("frame", function()
    if finished then return end
    frame = frame + 1
    if observe then
        local ok, err = pcall(observe)
        if not ok then
            log("error", err)
            finished = true
            log("done", 1)
            return
        end
    end
    local ok, err = coroutine.resume(main)
    if not ok then log("error", err) end
    if not ok or coroutine.status(main) == "dead" then
        finished = true
        log("done", 1)
    end
end)
