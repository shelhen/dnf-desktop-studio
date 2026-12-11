# 单项任务接口

此功能完成任务链中**当前选中的一个已接取任务 ID**，不是清空整条任务链，也不是只改同一任务里的某个击杀计数。不发奖励，不自动接取后继任务，不修改 PVF。

## 使用

在顶部选择角色，进入「任务助手 → DP2 任务管理」，刷新并选中一条任务。服务端会检查当前角色、接取状态和材料策略。只有验证通过时，「完成当前一项（无奖励）」才可点击。每次完成后清除选中，用户自行选择下一项再点击。

当前策略只认可结构明确的单一 NPC 对话任务。材料型、特殊脚本、附加动作、任务关联及未知结构均不开放；空 `req_items` 不能证明无材料。是否支持以本机 PVF 扫描和服务端核验为准，不支持所有无材料任务。

服务端确认完成后，**客户端需重新选人刷新任务显示**。现有 libuv 桥接没有经过验证的游戏主线程刷新入口，扩展不会在计时线程发送 `quest.update` 或网络包。

## 部署

适用于已具有本项目文件式桥接的本地 DP2 部署，使用配置中的 SSH 账号：

```powershell
.\.venv\Scripts\python.exe -m tools.install_quest_bridge
```

安装器读取真实 `n_quest/quest.lst`，为严格验证通过的任务生成白名单，并比较本地和服务端 `/home/neople/game/Script.pvf` 的 SHA-256。不匹配时停止；不修改或打包 PVF。

安装器备份 `/dp2/yebai/Work_Reload.lua` 后插入独立路由，安装 `server/quest_step.lua`，通过已有热加载机制启用。备份放在 `/dp2/desktop_studio/backups/`；请求回执放在 `/dp2/desktop_studio/receipts/`。能力检查失败会尝试恢复原文件，任何恢复错误会作为失败报告。安装过程不执行实际任务，不重启服务器。

白名单记录服务端 PVF 的大小、修改时间和 inode；资源变化后会拒绝执行，须重新安装生成策略。检查磁盘资源不等于验证游戏当前内存加载版本，部署者须保持已加载资源与磁盘一致。

## Python 调用

```python
from core.quest_service import preview_one, complete_one

# uid / charac_no / quest_id 必须来自当前选择，不能跨角色复用预检凭证。
preview = preview_one(charac_no, uid, quest_id)
if preview["allowed"]:
    result = complete_one(charac_no, uid, quest_id, preview["step_token"])
```

调用者应由一次明确的用户点击触发 `complete_one`，不能在轮询、重试或自动遍历中执行它。桌面界面已经处理点击互斥、切角色失效和关闭回调。

## 文件式 DP2 协议

接口通过已有 SSH/SFTP 命令通道传输，不额外开放 HTTP 端口。

| action | 请求字段 | 语义 |
| --- | --- | --- |
| `studio_capabilities` | `id` | 只读能力查询；返回协议版本、任务支持及技能三参数均未支持 |
| `quest_step_preview` | `id, uid, charac_no, quest_id` | 只读核验；返回 `allowed, reason, step_token`，凭证有效期 60 秒 |
| `quest_step_complete` | 上述目标字段、`step_token, request_id` | 只调用一次 `dpx.quest.clear(user, quest_id, false)`，之后读回状态 |

成功完成响应回显角色、任务和标准小写 UUID `request_id`，并包含：

```json
{
  "ok": true,
  "online": true,
  "changed_count": 1,
  "cleared": true,
  "reward_granted": false,
  "client_refresh": "reselect_character"
}
```

服务器在执行前写入 pending 回执，成功后保存结果。相同 UUID 重复请求只返回已有结果；pending 或无法确认的结果拒绝再次执行。客户端关闭所有写操作的自动重投。超时或读回失败不代表没有执行，必须先刷新核对；`QuestResultUnknownError.request_id` 保留核对标识。

这个通道沿用既有 DP2 桥接的运行上下文。目标前后检查、回执和 UI 互斥不能替代游戏引擎中的事务或线程同步，也不宣称原生 API 已通过所有并发场景验证。

## 验证范围

Python 测试覆盖校验、错误响应、一次提交、角色切换和超时。`tests/quest_step_server.lua` 用纯 mock 验证单次 clear、无奖励、不接后续任务、回执与错误分支：

```text
lua tests/quest_step_server.lua server/quest_step.lua
```

安装后的能力查询是只读验证；实际角色完成和客户端显示效果需由用户选择目标后验证。技能大小、冷却和伤害倍率的临时调节未实现，任务接口不会冒充技能接口。
