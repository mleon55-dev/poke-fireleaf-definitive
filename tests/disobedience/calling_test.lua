-- Calling-move replacements. calling.py appends this to followup_test.lua, so it
-- is one chunk and can extend that script's locals before the first frame.
--
-- Added records:
--   call|turn|actor|command terrain=N   a calling move's command is entered
--   stages|turn|actor|s,...;s,...       every battler's 8 stat stages, written
--                                       after "use" and before "done"
-- Added forced rolls, all 0: Assist takes its first eligible move and Sleep
-- Talk takes slot 0. The partner's Protect succeeds, and the foe trainers' AI
-- draws are pinned; left alone, their values follow the frame they are drawn
-- on, which differs between builds. Every foe knows one move.

local STAT_STAGES = 0x18 -- in struct BattlePokemon
local CALLING = {"Cmd_trymirrormove", "Cmd_assistattackselect", "Cmd_callterrainattack",
                 "Cmd_metronome", "Cmd_trychoosesleeptalkmove"}
local ZERO = {"Cmd_assistattackselect", "Cmd_trychoosesleeptalkmove", "Cmd_setprotectlike",
              "BattleAI_SetupAIData", "BattleAI_ChooseMoveOrAction", "Cmd_get_ability"}
local baseRoll, baseBreakpoints, baseLog = roll, setBreakpoints, log

roll = function(caller)
    for _, name in ipairs(ZERO) do
        if within(caller, CFG.sites[name]) then return 0 end
    end
    return baseRoll(caller)
end

local function stages()
    local all = {}
    for b = 0, battlers() - 1 do
        local values = {}
        for i = 0, 7 do values[#values + 1] = emu:read8(mon(b, STAT_STAGES + i)) end
        all[#all + 1] = table.concat(values, ",")
    end
    return table.concat(all, ";")
end

log = function(kind, ...)
    if kind == "done" then baseLog("stages", turn(), actor, stages()) end
    baseLog(kind, ...)
    if kind == "use" then baseLog("stages", turn(), actor, stages()) end
end

setBreakpoints = function()
    baseBreakpoints()
    for _, name in ipairs(CALLING) do
        emu:setBreakpoint(function()
            if not battleStarted then return end
            log("call", turn(), actor, name .. " terrain=" .. emu:read8(S.gBattleTerrain))
        end, S[name])
    end
end
