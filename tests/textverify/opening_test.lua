-- Boots with no input and saves a frame every STEP frames through the copyright
-- screen and the GAME FREAK logo. run.py prepends CFG and judges the pictures.
local STEP, LAST = 6, 960

local out = assert(io.open(CFG.log, "w"))
local frame, finished = 0, false
out:write("started=1\n")
out:flush()

callbacks:add("frame", function()
    if finished then return end
    frame = frame + 1
    if frame % STEP == 0 then
        emu:screenshot(string.format("%s/frame-%04d.png", CFG.dir, frame))
    end
    if frame >= LAST then
        finished = true
        out:write("done=1\n")
        out:close()
    end
end)
