# 开始使用

本项目用于自行管理且获得授权的私服或本地测试环境。没有数据库、游戏资源和服务端桥接时，可以运行界面演示和自动化测试，但不能直接使用发件、任务或运维功能。

## 安装代码

使用 Windows 11 和 64 位 Python 3.14，在仓库根目录执行：

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json
```

若已有 `config.json`，先保留原配置，不要直接覆盖。依赖版本来自已验证环境，其他 Python/Qt 版本尚未完成同等回归。

## 配置自己的环境

编辑本地 `config.json`，或启动后在「配置」弹窗填写。JSON 中的 Windows 反斜杠需写为 `\\`；使用界面选择路径可避免手写转义。

| 配置组 | 字段 | 说明 |
| --- | --- | --- |
| `server` | `host`、`mysql_port`、`mysql_user`、`mysql_password` | 自己服务端数据库的地址与账号；示例没有有效凭据 |
| `server` | `ssh_port`、`ssh_user`、`ssh_password` | 运维/桥接相关操作需要的 SSH 接入信息 |
| `paths` | `client_dir` | 自己合法准备的客户端目录 |
| `paths` | `pvf_path` | 对应版本的 `Script.pvf` 文件 |
| `paths` | `imagepacks2_dir` | 对应客户端的 `ImagePacks2` 目录，供图标和预览读取 |
| `paths` | `vmx_path`、`vmrun_path` | 仅需 VMware 控制时填写指定 VMX 与 `vmrun.exe` 路径 |
| `paths` | `launcher_name` | 客户端目录中的启动器文件名，示例为 `DOFLogin.exe` |
| `ui` | `last_account_uid`、`last_charac_no` | 本机上次选择，初次使用留为 `null` |

`config.json`、`data/`、`backups/`、日志和构建产物已被 `.gitignore` 排除。忽略规则不能移除已经提交的秘密；发布前仍须检查提交内容。不要把数据库或私有资源放进 `docs/screenshots/`。

## 第一次启动

```powershell
.\.venv\Scripts\python.exe main.py
```

1. 先核对配置路径和连接目标。
2. 使用应用提供的资源索引操作导入自己的 PVF；仓库未包含预置物品数据库。
3. 在顶部选择账号与角色，确认名称与 ID 后再操作对应页面。
4. 浏览拍卖行、悬停看属性、试穿搭配，先熟悉只读流程。
5. 对编辑、清理、发件、PVF 发布或运维动作，按自己测试环境的备份与验证流程逐步使用。

不使用 VMware 功能时无需填写虚拟机路径。虚拟机操作只应指向自己明确配置的测试 VM；本项目不要求改宿主机 VMnet8。

## 没有服务器时的演示

```powershell
.\.venv\Scripts\python.exe -m tools.render_demo_screenshots
.\.venv\Scripts\python.exe -m tests.gui_smoke
```

截图工具构造临时数据库、虚构物品和原创几何图像，捕获真实 Qt 控件；不会展示真实账号或读取 NPK/PVF。它不是生产模式开关，也不是服务端模拟器。GUI 冒烟另有断言和错误报告，用来验证交互与异步生命周期。

公开截图的来源见 [截图说明](screenshots/README.md)。

## 常见情况

| 现象 | 排查方向 |
| --- | --- |
| 无图标或动画 | 核对 PVF 与 ImagePacks2 是否来自同一资源版本，是否完成索引；仓库未包含资源 |
| 图鉴为空 | 公开仓库不携带 `studio.db`；从自己的资源建立索引 |
| 角色操作提示在线状态未知 | 检查相应 DP2 桥接和连接配置；不要绕过离线写入守卫 |
| 技能编辑后没有立即变化 | 编辑生成资源修改；生效是否需重载/重启由实际加载机制决定，不承诺任意运行时修改 |
| 只复制 EXE 后不能运行 | 复制完整 `DNFDesktopStudio` 目录及 `_internal` |
| 更换资源后仍见旧预览 | 重新保存资源配置并刷新页面；缓存按元数据失效，详细边界见审查记录 |

## 重新打包

自己使用的本地构建：

```powershell
.\.venv\Scripts\python.exe build_exe.py
```

准备公共分发时使用：

```powershell
.\.venv\Scripts\python.exe build_exe.py --public
```

公共构建使用 `config.example.json`，不复制本地 `studio.db`。输出采用 onedir/windowed，需保留完整目录。分发前仍检查配置、数据库、备份及日志，确认没有个人数据或不可分发资源。工具代码的公开不等于取得游戏资源的分发权限。
