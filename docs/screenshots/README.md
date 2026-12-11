# 公共演示截图

此目录仅保存 `tools/render_demo_screenshots.py` 生成的公开演示图片：

| 文件 | 内容 |
| --- | --- |
| `dashboard.png` | 虚构账号与角色的基础数据页 |
| `catalog.png` | 虚构物品图鉴、属性和发件表单 |
| `wardrobe.png` | 装扮卡片与原创几何示意模型 |
| `workshop.png` | 演示装备模板与结构化编辑器 |
| `tasks.png` | 1280×768 单项任务管理，虚构对话任务与预检结果；只展示无奖励操作，不实际完成任务 |
| `settings-dialog.png` | 中文设置弹窗，不含真实凭据或路径 |
| `confirmation-dialog.png` | 中文危险操作确认，默认选择“否”，不执行删除 |

截图来自真实 Qt 控件。所有账号、角色、物品名称与数值均为演示数据；图标和模型由 Pillow 从几何图形绘制，不从游戏客户端提取，也不代表实际 NPK 预览效果。截图时使用临时 SQLite 和配置，网络/真实服务器操作被禁用。

重新生成：

```powershell
.\.venv\Scripts\python.exe -m tools.render_demo_screenshots
```

仅重新生成任务管理截图：加参数 `--tasks-only`。任务预检完全由 mock 返回，完成接口被禁止调用；图片不表示真实服务器执行验证。

不要将真实账号截图、凭据、游戏提取图像或私有运行报告放入此目录。
