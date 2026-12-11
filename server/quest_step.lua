-- Desktop Studio: one accepted quest ID, no rewards, no following quest.
-- Uses only documented DPX quest API; no addresses, memory patches or packets.
local M = {}
local DEPLOYMENT_ID = 'development'

local function positive_integer(v)
    return type(v) == 'number' and v > 0 and v <= 2147483647 and v == math.floor(v)
end

local function request_id_ok(v)
    return type(v) == 'string' and #v == 36 and v:match('^[a-f0-9%-]+$') ~= nil
end

function M.new(env)
    local previews, serial = {}, 0
    local function handle(cmd)
        local action = cmd.action
        if action ~= 'quest_step_preview' and action ~= 'quest_step_complete'
            and action ~= 'studio_capabilities' then return nil end
        if action == 'studio_capabilities' then
            local policy, reason = env.policy()
            local count = 0
            if policy then
                for _, allowed in pairs(policy.allowed) do
                    if allowed == true then count = count + 1 end
                end
            end
            return {id=cmd.id, ok=true, protocol=1, deployment_id=DEPLOYMENT_ID,
                quest_step=policy ~= nil and count > 0,
                policy_ready=policy ~= nil, allowed_quests=count, reason=reason,
                skill_size=false, skill_cooldown=false, skill_damage=false,
                client_refresh='reselect_character', rewards=false}
        end
        local res = {id=cmd.id, ok=false, online=false, charac_no=cmd.charac_no,
            quest_id=cmd.quest_id, request_id=cmd.request_id}
        local function fail(reason)
            res.ok = false
            res.error = reason
            return res
        end
        if not positive_integer(cmd.uid) or not positive_integer(cmd.charac_no)
            or not positive_integer(cmd.quest_id) then return fail('invalid_target') end
        local identity = tostring(cmd.uid)..':'..tostring(cmd.charac_no)..':'..tostring(cmd.quest_id)
        local user = env.find_user(cmd.uid)
        if not user then return fail('character_offline') end
        res.online = true
        if user:GetCharacNo() ~= cmd.charac_no then return fail('character_changed') end
        if action == 'quest_step_complete' then
            if not request_id_ok(cmd.request_id) then return fail('invalid_request_id') end
            local existing, read_error = env.read_receipt(cmd.request_id)
            if read_error then return fail('receipt_unreadable') end
            if existing then
                if existing.identity ~= identity then return fail('request_id_conflict') end
                if existing.result then
                    local cached = existing.result
                    cached.id = cmd.id
                    cached.replayed = true
                    return cached
                end
                return fail('result_unknown_refresh_first')
            end
        end
        local policy, policy_error = env.policy()
        if not policy then return fail(policy_error or 'policy_unavailable') end
        local allowed = policy.allowed[tostring(cmd.quest_id)] == true
        local q = env.quest
        local info = q.info(user.cptr, cmd.quest_id)
        if not info or info.is_cleared or not q.has(user.cptr, cmd.quest_id) then
            return fail('quest_not_current')
        end
        if action == 'quest_step_preview' then
            res.ok, res.allowed = true, allowed
            res.reason = allowed and 'verified_plain_dialogue' or 'materials_or_conditions_unverified'
            if allowed then
                serial = serial + 1
                local token = identity..':'..tostring(env.now())..':'..tostring(serial)
                previews[identity] = {token=token, expires=env.now()+60, policy=policy.digest}
                res.step_token = token
            end
            return res
        end
        if not allowed then return fail('materials_or_conditions_unverified') end
        local preview = previews[identity]
        if not preview or preview.token ~= cmd.step_token or preview.expires < env.now()
            or preview.policy ~= policy.digest then return fail('preview_expired') end
        -- Consume before mutation. A lost reply must never cause a second clear.
        previews[identity] = nil
        if not env.write_receipt(cmd.request_id, {identity=identity, state='pending'}) then
            return fail('receipt_write_failed')
        end
        if user:GetCharacNo() ~= cmd.charac_no then return fail('character_changed') end
        local success, cleared = pcall(q.clear, user.cptr, cmd.quest_id, false)
        if not success or cleared ~= true then return fail('clear_failed_refresh_first') end
        local read_ok, after = pcall(q.info, user.cptr, cmd.quest_id)
        if not read_ok or not after or after.is_cleared ~= true then
            return fail('result_unknown_refresh_first')
        end
        res.ok, res.cleared, res.reward_granted = true, true, false
        res.changed_count, res.client_refresh = 1, 'reselect_character'
        res.message = '仅当前任务已标记完成（无奖励）；重新选人刷新，不自动接取下一项。'
        if not env.write_receipt(cmd.request_id, {identity=identity, state='done', result=res}) then
            return fail('result_unknown_refresh_first')
        end
        return res
    end
    return handle
end

-- Production adapter. Existing bridge owns SSH file transport and serial dispatch.
-- It must not call quest.update or send client packets from its libuv timer.
function M.dispatch(cmd, context)
    if not M._handler then
        local json, lfs = context.json, require('lfs')
        local base = '/dp2/desktop_studio'
        local function read_json(path)
            local file, err = io.open(path, 'rb')
            if not file then return nil, err end
            local raw = file:read('*a'); file:close()
            local ok, value = pcall(json.decode, raw)
            if not ok or type(value) ~= 'table' then return nil, 'invalid_json' end
            return value
        end
        M._handler = M.new({
            quest=context.quest, now=os.time,
            find_user=function(uid)
                local ptr = context.world.FindUserByAcc(uid)
                return ptr and context.game.fac.user(ptr) or nil
            end,
            policy=function()
                local manifest = read_json(base..'/quest_policy.json')
                if not manifest or manifest.schema ~= 1 then return nil, 'policy_unavailable' end
                local file = manifest.server_pvf
                if type(file) ~= 'table' or type(manifest.allowed_quest_ids) ~= 'table'
                    or type(manifest.pvf_sha256) ~= 'string' then return nil, 'policy_invalid' end
                local stat = lfs.attributes(file.path)
                if not stat or stat.size ~= file.size or stat.modification ~= file.modification
                    or stat.ino ~= file.ino then return nil, 'pvf_changed_reinstall_policy' end
                local allowed = {}
                for _, id in ipairs(manifest.allowed_quest_ids) do
                    if positive_integer(id) then allowed[tostring(id)] = true end
                end
                return {allowed=allowed, digest=manifest.pvf_sha256}
            end,
            read_receipt=function(id)
                local path = base..'/receipts/'..id..'.json'
                if not lfs.attributes(path) then return nil end
                return read_json(path)
            end,
            write_receipt=function(id, record)
                local path = base..'/receipts/'..id..'.json'
                local file = io.open(path..'.tmp', 'wb')
                if not file then return false end
                local ok = file:write(json.encode(record))
                local closed = file:close()
                if not ok or not closed then return false end
                return os.rename(path..'.tmp', path) and true or false
            end,
        })
    end
    local ok, result = pcall(M._handler, cmd)
    if ok then return result end
    if cmd.action == 'quest_step_preview' or cmd.action == 'quest_step_complete' then
        return {id=cmd.id, ok=false, error='quest_interface_error_refresh_first',
            request_id=cmd.request_id, charac_no=cmd.charac_no, quest_id=cmd.quest_id}
    end
    return nil
end

return M
