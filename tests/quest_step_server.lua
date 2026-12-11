-- Pure Lua 5.1+ contract tests. No game, native APIs, network or filesystem writes.
-- Run: lua tests/quest_step_server.lua server/quest_step.lua
local module = dofile(assert(arg[1], 'Pass the path to server/quest_step.lua'))
local passed, failed = 0, 0
local REQUEST = 'd86f4ea1-4569-4321-8cd6-9e8c40d4aca0'

local function copy(value)
    if type(value) ~= 'table' then return value end
    local result = {}
    for key, item in pairs(value) do result[key] = copy(item) end
    return result
end

local function same(actual, expected, label)
    assert(actual == expected, (label or 'value') .. ': expected ' .. tostring(expected) .. ', got ' .. tostring(actual))
end

local function run(name, test)
    local ok, err = pcall(test)
    if ok then
        passed = passed + 1
        print('PASS ' .. name)
    else
        failed = failed + 1
        print('FAIL ' .. name .. ': ' .. tostring(err))
    end
end

local function fixture()
    local f = {
        clock = 1000, charac_no = 91, uid = 7, quest_id = 123,
        accepted = true, cleared = false, offline = false,
        policy = {allowed = {['123'] = true, ['124'] = true}, digest = 'fixture-policy-a'},
        receipts = {}, clear_calls = {}, info_calls = 0, writes = 0,
    }
    local user = {cptr = {fixture = true}}
    function user:GetCharacNo() return f.charac_no end
    local env = {
        now = function() return f.clock end,
        find_user = function(uid)
            if not f.offline and uid == f.uid then return user end
        end,
        policy = function() return f.policy, f.policy_error end,
        read_receipt = function(id)
            if f.read_receipt_error then return nil, 'fixture-unreadable' end
            return copy(f.receipts[id])
        end,
        write_receipt = function(id, record)
            f.writes = f.writes + 1
            if f.fail_write_number == f.writes then return false end
            -- Copy to model JSON serialization; later mutation cannot alter disk.
            f.receipts[id] = copy(record)
            return true
        end,
        quest = {},
    }
    env.quest.has = function(handle, qid)
        same(handle, user.cptr, 'user handle')
        return f.accepted
    end
    env.quest.info = function(handle, qid)
        same(handle, user.cptr, 'user handle')
        f.info_calls = f.info_calls + 1
        if #f.clear_calls > 0 then
            if f.after_info == 'throw' then error('fixture readback failure') end
            if f.after_info == 'nil' then return nil end
            if f.after_info == 'not_cleared' then return {id = qid, is_cleared = false} end
        end
        if f.missing_info then return nil end
        return {id = qid, is_cleared = f.cleared, type = 0, min_level = 1, max_level = 99}
    end
    env.quest.clear = function(handle, qid, has_expose)
        same(handle, user.cptr, 'user handle')
        f.clear_calls[#f.clear_calls + 1] = {quest_id = qid, has_expose = has_expose}
        if f.clear_mode == 'throw' then error('fixture clear failure') end
        if f.clear_mode == 'false' then return false end
        f.cleared = true
        return true
    end
    -- Tripwires: the feature must not advance a chain, batch tasks, or send packets.
    env.quest.accept = function() error('quest.accept must never be called') end
    env.quest.all = function() error('quest.all must never be called') end
    env.quest.update = function() error('quest.update must never be called') end
    f.handle = module.new(env)
    function f:command(action, changes)
        local cmd = {id = 11, action = action, uid = 7, charac_no = 91, quest_id = 123}
        for key, value in pairs(changes or {}) do cmd[key] = value end
        return cmd
    end
    function f:preview(changes)
        return self.handle(self:command('quest_step_preview', changes))
    end
    function f:complete(token, changes)
        local cmd = self:command('quest_step_complete', {request_id = REQUEST, step_token = token})
        for key, value in pairs(changes or {}) do cmd[key] = value end
        return self.handle(cmd)
    end
    function f:token()
        local result = self:preview()
        same(result.ok, true, 'preview ok')
        same(result.allowed, true, 'preview allowed')
        assert(type(result.step_token) == 'string' and result.step_token ~= '')
        return result.step_token
    end
    return f
end

local function refused(result, expected)
    same(result.ok, false, 'rejection ok flag')
    same(result.error, expected, 'rejection reason')
end

run('one accepted quest, no reward, no expose, no chain or packet calls', function()
    local f = fixture()
    local result = f:complete(f:token())
    same(result.ok, true)
    same(result.charac_no, 91)
    same(result.quest_id, 123)
    same(result.request_id, REQUEST)
    same(result.changed_count, 1)
    same(result.cleared, true)
    same(result.reward_granted, false)
    same(result.client_refresh, 'reselect_character')
    same(#f.clear_calls, 1)
    same(f.clear_calls[1].quest_id, 123)
    same(f.clear_calls[1].has_expose, false)
    same(f.writes, 2)
    same(f.receipts[REQUEST].state, 'done')
end)

run('wrong online character is rejected before mutation', function()
    local f = fixture()
    local token = f:token()
    f.charac_no = 92
    refused(f:complete(token), 'character_changed')
    same(#f.clear_calls, 0)
    same(f.writes, 0)
end)

run('offline target is rejected', function()
    local f = fixture()
    f.offline = true
    refused(f:preview(), 'character_offline')
    same(#f.clear_calls, 0)
end)

run('unaccepted, already cleared, or missing quest cannot complete', function()
    for _, condition in ipairs({'accepted', 'cleared', 'missing_info'}) do
        local f = fixture()
        local token = f:token()
        f[condition] = condition ~= 'accepted'
        refused(f:complete(token), 'quest_not_current')
        same(#f.clear_calls, 0)
        same(f.writes, 0)
    end
end)

run('unverified material or condition policy denies preview and completion', function()
    local f = fixture()
    f.policy.allowed['123'] = nil
    local preview = f:preview()
    same(preview.ok, true)
    same(preview.allowed, false)
    same(preview.reason, 'materials_or_conditions_unverified')
    same(preview.step_token, nil)
    refused(f:complete('invented-token'), 'materials_or_conditions_unverified')
    same(#f.clear_calls, 0)
end)

run('expired preview cannot complete', function()
    local f = fixture()
    local token = f:token()
    f.clock = f.clock + 61
    refused(f:complete(token), 'preview_expired')
    same(#f.clear_calls, 0)
end)

run('missing or superseded preview token cannot complete', function()
    local f = fixture()
    local previous = f:token()
    local current = f:token()
    assert(previous ~= current)
    refused(f:complete(previous), 'preview_expired')
    refused(f:complete(nil), 'preview_expired')
    same(#f.clear_calls, 0)
end)

run('duplicate successful UUID replays receipt and clears only once', function()
    local f = fixture()
    local token = f:token()
    same(f:complete(token).ok, true)
    local replay = f:complete(token, {id = 12})
    same(replay.ok, true)
    same(replay.replayed, true)
    same(replay.id, 12)
    same(replay.request_id, REQUEST)
    same(replay.changed_count, 1)
    same(#f.clear_calls, 1)
    same(f.writes, 2)
end)

run('pending receipt refuses a repeated request', function()
    local f = fixture()
    f.receipts[REQUEST] = {identity = '7:91:123', state = 'pending'}
    refused(f:complete('unused'), 'result_unknown_refresh_first')
    same(#f.clear_calls, 0)
    same(f.info_calls, 0)
    same(f.writes, 0)
end)

run('receipt read failure refuses mutation', function()
    local f = fixture()
    local token = f:token()
    f.read_receipt_error = true
    refused(f:complete(token), 'receipt_unreadable')
    same(#f.clear_calls, 0)
end)

run('pending journal write failure never clears', function()
    local f = fixture()
    local token = f:token()
    f.fail_write_number = 1
    refused(f:complete(token), 'receipt_write_failed')
    same(#f.clear_calls, 0)
    same(f.receipts[REQUEST], nil)
end)

run('final journal failure returns unknown and leaves pending receipt', function()
    local f = fixture()
    local token = f:token()
    f.fail_write_number = 2
    refused(f:complete(token), 'result_unknown_refresh_first')
    same(#f.clear_calls, 1)
    same(f.receipts[REQUEST].state, 'pending')
    refused(f:complete(token), 'result_unknown_refresh_first')
    same(#f.clear_calls, 1)
end)

run('clear false or exception retains pending receipt and cannot repeat', function()
    for _, mode in ipairs({'false', 'throw'}) do
        local f = fixture()
        local token = f:token()
        f.clear_mode = mode
        refused(f:complete(token), 'clear_failed_refresh_first')
        same(#f.clear_calls, 1)
        same(f.receipts[REQUEST].state, 'pending')
        refused(f:complete(token), 'result_unknown_refresh_first')
        same(#f.clear_calls, 1)
    end
end)

run('failed, absent, or negative readback never reports completion', function()
    for _, mode in ipairs({'throw', 'nil', 'not_cleared'}) do
        local f = fixture()
        local token = f:token()
        f.after_info = mode
        refused(f:complete(token), 'result_unknown_refresh_first')
        same(#f.clear_calls, 1)
        same(f.receipts[REQUEST].state, 'pending')
        refused(f:complete(token), 'result_unknown_refresh_first')
        same(#f.clear_calls, 1)
    end
end)

run('changed policy digest invalidates prior preview', function()
    local f = fixture()
    local token = f:token()
    f.policy.digest = 'fixture-policy-b'
    refused(f:complete(token), 'preview_expired')
    same(#f.clear_calls, 0)
end)

run('policy removal and unavailable policy refuse mutation', function()
    local f = fixture()
    local token = f:token()
    f.policy.allowed['123'] = false
    refused(f:complete(token), 'materials_or_conditions_unverified')
    f.policy = nil
    f.policy_error = 'pvf_changed_reinstall_policy'
    refused(f:complete(token), 'pvf_changed_reinstall_policy')
    same(#f.clear_calls, 0)
end)

run('reusing UUID for another quest is a conflict, not another completion', function()
    local f = fixture()
    local token = f:token()
    same(f:complete(token).ok, true)
    refused(f:complete(token, {quest_id = 124}), 'request_id_conflict')
    same(#f.clear_calls, 1)
end)

run('strict positive integer targets reject boolean, string and fractions', function()
    for _, key in ipairs({'uid', 'charac_no', 'quest_id'}) do
        for _, value in ipairs({true, false, 0, -1, '91', 1.5, 2147483648}) do
            local f = fixture()
            local changes = {}
            changes[key] = value
            refused(f:preview(changes), 'invalid_target')
            same(#f.clear_calls, 0)
        end
    end
end)

run('invalid request ID is rejected', function()
    for _, value in ipairs({true, 7, '', '../escape', 'not-a-uuid'}) do
        local f = fixture()
        refused(f:complete(f:token(), {request_id = value}), 'invalid_request_id')
        same(#f.clear_calls, 0)
    end
end)

run('legacy and unrelated actions are left for the existing bridge', function()
    local f = fixture()
    for _, action in ipairs({'quest_list', 'quest_ready', 'quest_skip', 'quest_ready_all', 'other_action'}) do
        same(f.handle(f:command(action)), nil)
    end
    same(#f.clear_calls, 0)
    same(f.info_calls, 0)
end)

run('capabilities state no reward and character reselection limitation', function()
    local f = fixture()
    local result = f.handle({id = 11, action = 'studio_capabilities'})
    same(result.ok, true)
    same(result.quest_step, true)
    same(result.policy_ready, true)
    same(result.allowed_quests, 2)
    same(result.deployment_id, 'development')
    same(result.rewards, false)
    same(result.client_refresh, 'reselect_character')
    same(result.skill_size, false)
    same(result.skill_cooldown, false)
    same(result.skill_damage, false)
    same(#f.clear_calls, 0)
end)

run('capabilities refuse an unavailable or empty material policy', function()
    local f = fixture()
    f.policy, f.policy_error = nil, 'pvf_changed_reinstall_policy'
    local result = f.handle({id=12, action='studio_capabilities'})
    same(result.ok, true)
    same(result.quest_step, false)
    same(result.policy_ready, false)
    same(result.reason, 'pvf_changed_reinstall_policy')
    f.policy = {allowed={}, digest='empty'}
    result = f.handle({id=13, action='studio_capabilities'})
    same(result.quest_step, false)
    same(result.allowed_quests, 0)
    same(#f.clear_calls, 0)
end)

print(string.format('RESULT %d passed, %d failed', passed, failed))
if failed > 0 then os.exit(1) end
