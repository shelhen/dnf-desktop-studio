# DNF Desktop Studio

**璀璨85完结版 · Python / PySide6 原生桌面控制台**

把账号角色、物品图鉴、邮件、装扮预览、装备技能编辑和本地运维放进同一个 Windows 工作台。顶部选择一次角色，各页签共用当前目标；图鉴支持职业筛选、属性悬停、批量清单和跨页试穿。

面向自行管理、获得授权的私服与本地测试环境。本项目不是官方产品，与游戏权利方无关联；仓库不提供游戏客户端、服务端、`Script.pvf`、NPK、账号数据库或可用的服务器凭据。

![拍卖行与发件工作台，使用虚构数据](docs/screenshots/catalog.png)

> 所有截图来自真实 Qt 界面，使用临时数据库、虚构角色与原创几何示意图。截图没有连接真实服务器；示意图不是游戏资源，也不代表实际资源包的渲染效果。

## 七个工作区

| 工作区 | 主要用途 |
| --- | --- |
| 基础数据 | 查询账号和角色，统一切换目标，查看连接状态和角色概况 |
| 超级功能 | 集中操作常用 GM 数据；涉及离线写入时检查在线状态 |
| 拍卖行发件 | 职业/分类/品级筛选，属性详情，单件与批量邮件，补给包模板 |
| 时装商城 | 按部位浏览与试穿，人物/宠物预览，搭配清单与邮件发放 |
| 物品与邮箱 | 分类背包、时装、宠物及未领取邮件，查看属性、编辑强化或数量、多选删除与快捷清理 |
| 任务助手 | DP2 单项对话任务（无奖励）、前台按住连发、按职业和技能保存本地战斗方案 |
| 工坊与运维 | 结构化 `.equ` / `.skl` 编辑、NUT 文本、待发布队列、PVF 备份打包，以及已配置的 SSH/VMware 操作 |

<details>
<summary>更多界面截图</summary>

### 角色与账号

![账号角色工作区，使用虚构数据](docs/screenshots/dashboard.png)

### 装扮商城

![装扮商城，原创示意模型与虚构物品](docs/screenshots/wardrobe.png)

### 装备设计器

![装备设计器，使用演示模板](docs/screenshots/workshop.png)

### 中文设置弹窗

![中文设置弹窗，空白演示配置](docs/screenshots/settings-dialog.png)

### 中文操作确认

![中文确认弹窗，演示操作且默认取消](docs/screenshots/confirmation-dialog.png)

### 单项任务完成

![任务助手，虚构任务与模拟验证](docs/screenshots/tasks.png)

### 分类背包

![装备格子和所选物品详情](docs/screenshots/inventory.png)

### 连发与战斗方案

![按键布局和间隔设置](docs/screenshots/repeater.png)

![按职业保存的本地战斗方案](docs/screenshots/combat.png)

</details>

## 从源码运行

已验证环境为 **Windows 11、64 位 CPython 3.14、PySide6 6.12.1**。连发与 VMware 集成为 Windows 功能；未验证 Linux/macOS 运行兼容性。

在项目根目录的 PowerShell 中执行：

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json
.\.venv\Scripts\python.exe main.py
```

`config.json` 留在本机，不应提交。首次使用先打开右上角「配置」，填写自己环境的 MySQL/SSH 账号和资源路径；空白示例不能直接操作服务器。详细说明见 [开始使用](docs/GETTING_STARTED.md)。

只想看界面、没有服务器或游戏资源时，可运行隔离的演示截图工具：

```powershell
.\.venv\Scripts\python.exe -m tools.render_demo_screenshots
```

它使用临时数据，不读取真实账号或游戏资源，不连接服务器，生成 `docs/screenshots/` 中的演示图片。

## 常用流程

1. 配置连接与资源路径，建立本地图鉴索引。
2. 在顶部选择账号与角色，确认当前操作目标。
3. 在拍卖行筛选物品，查看属性，加入发件清单或转到商城试穿。
4. 编辑装备/技能时，选择模板、修改参数、查看源码，再加入待发布队列。
5. 按自己的测试与备份流程验证后，再执行发布或数据库操作。

`Ctrl+1` 至 `Ctrl+7` 切换工作区，`Ctrl+R` 刷新账号及状态。长属性提示支持滚动；商城卡片会随窗口和分栏宽度重排。

### 筛选、背包和任务助手

- 拍卖行和时装商城的最低、最高等级都直接填数字，按回车筛选。留空或填 0 表示不限，可只填一端。调整等级后从第一页开始。
- 物品栏按装备、消耗品、材料、副职业、任务等分类。单击格子看属性，双击编辑，按住 Ctrl 或 Shift 多选。背包修改前先退回选择频道，在线状态未知时会停止写入。
- 未穿戴时装和光环分开清理。宠物栏无法自动辨认随行宠物，清理前须指定保留对象或确认未携带。清空普通包裹包含任务物品和快捷栏，清空邮箱涉及所有邮件，操作前请核对角色和范围。
- 在任务助手中勾选要连发的键，默认间隔 45 毫秒。切回 DNF 后按 F9 开启，按住已选键触发。松开或切出游戏停止发送，任意窗口按 F9 可暂停连发和拾取。聊天前请先暂停。计数表示 Windows 已接收的输入次数。客户端内置连发、独立 DAF 浮窗与 Studio 分属不同设置。
- 战斗 BUFF 与技能方案按职业保存在 `data/combat_plans.json`。四维填增加点数，三速、暴击率和伤害分别填写增幅。选择技能后按原值的百分比设置冷却、伤害、大小，例如冷却 80% 表示用时缩短 20%。此页只保存本地方案，未接入游戏实时效果，不发药、不发布 PVF。

任务助手新增「完成当前一项（无奖励）」：选择一个已接取任务，等待服务器核验后点击。只处理这个任务 ID，不领取奖励、不接取或完成后续任务。当前仅开放通过严格条件检查的普通 NPC 对话任务；材料、特殊脚本及未知条件均拒绝。游戏内需要重新选人刷新显示。部署方法与 Python / DP2 协议见 [单项任务接口](docs/QUEST_STEP_API.md)。

## 工程设计

- `core/` 提供本地索引、数据库、资源解析、预览及业务门面，`ui/` 负责 Qt 界面。
- 异步读取使用请求代次与控件生命周期保护，避免快速切换角色或分页时被旧结果覆盖。
- 共享图标队列提供去重、批量 SQLite 读取和有界 LRU；NPK 目录索引可持久复用并按资源元数据失效。
- 保留目标服务端的 MySQL 5.1 `latin1` 兼容约定、邮件路由、61 字节槽位格式及 PVF 对齐/备份行为。

结构说明见 [工程结构](docs/ARCHITECTURE.md)，使用边界见 [已知限制](docs/KNOWN_LIMITATIONS.md)。

## 测试与打包

```powershell
.\.venv\Scripts\python.exe -m compileall -q main.py build_exe.py core ui tests tools
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
.\.venv\Scripts\python.exe -m tests.gui_smoke
.\.venv\Scripts\python.exe -m tests.gui_smoke --native
.\.venv\Scripts\python.exe build_exe.py --public
```

GUI 冒烟使用临时数据和模拟服务，覆盖七个工作区、分页、角色切换、试穿、长属性提示以及关闭期间的回调。报告默认写到被 Git 忽略的 `artifacts/`。GitHub Actions 在 Windows / Python 3.14 上执行编译、单元测试与 GUI 冒烟检查。

公共构建 `--public` 使用示例配置，不复制本地 `studio.db`。自己使用可执行不带该参数的 `build_exe.py`。输出为 `dist/DNFDesktopStudio/DNFDesktopStudio.exe`；这是 **onedir** 分发，需保留整个目录及 `_internal`，不能只复制 EXE。公开分发前仍须检查配置与目录内容，不能发布自己的凭据、数据库或游戏资源。

## 适用范围与限制

- 针对特定 85 版本数据和资源格式，不承诺兼容所有客户端、数据库结构或自定义资源包。
- 账号、邮件、GM、在线任务与运维功能需要相应数据库、权限、SSH 或 DP2 环境。仓库不会自动部署一套可用服务端。
- 装备/技能编辑生成的是资源修改和发布队列。**临时技能大小、冷却、伤害修改当前未支持**，也不提供游戏进程附加或注入；PVF 修改的生效方式取决于实际加载机制。
- 在线状态无法确认时，相关离线数据库写入会被阻止。客户端预检不能取代服务端事务与跨进程互斥。
- 自动化测试不等于实机领取邮件、真实 PVF 发布、运行时效果和远程失败回滚验证；在自己的隔离环境中验证后再使用。
- 持久索引按路径、文件大小和时间戳失效，不是内容哈希。单次实测索引从 5.320 秒降至 0.531 秒，仅说明索引阶段收益，不能代表整体启动提速十倍。
- 不附带受版权保护的游戏资源；自行准备并确认使用、修改和分发权限。

提交问题时，请附 Python/Qt 版本、复现步骤和脱敏日志，不要上传密码、真实账号数据、客户端资源或虚拟机文件。

## License

尚未指定许可证。
