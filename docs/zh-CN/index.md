# OK-SP 安装与设置

OK-SP 是独立维护的《白银之城》Windows 助手，通过窗口画面和中文 OCR 识别界面。仅支持简体中文游戏界面。

> **账号风险**　游戏规则禁止第三方辅助工具和模拟操作，使用可能导致账号受限或封禁。请遵守游戏规则，勿在游戏中使用自动化功能。

## 选择安装包

从 [GitHub 正式版](https://github.com/Els00Qan/ok-sp/releases/latest) 选择一种即可。所有版本均适用于 Windows x64，无需另装 Python。

| 文件 | 适用场景 |
| --- | --- |
| `*-setup-版本.exe` | 推荐使用 PyAppify 原生启动器。完整安装版通过 Git 和 pip 更新。 |
| `*-http-update.exe` | 使用 PyAppify 原生启动器，支持 GitHub 和 Mirror 酱更新。 |
| `*-full-v版本.zip` | 便携版。完整解压到可写目录后运行 `ok-sp/ok-sp.exe`，在 PyAppify 原生启动器点击「启动应用」。 |

正式版 HTTP 安装包也可从 [百度网盘](https://pan.baidu.com/s/1bZzuUSgGQz5lQwk7iECnAQ?pwd=xy6b)（提取码 `xy6b`）或 [夸克网盘](https://pan.quark.cn/s/0c71b7b00bda) 免费下载，文件名为 `ok-sp-v版本.exe`。[Mirror 酱](https://mirrorchyan.com/zh/projects?rid=ok-sp) 需要 CD-KEY。

## 首次检查

1. 打开助手，进入「窗口采集」。使用默认按键，将游戏窗口设为 16∶9，至少 1280 × 720。
2. 点击「仅识别一次」，核对预览中顶部和底部控件的位置。识别有误时先检查窗口尺寸与语言。
3. 在左侧选择任务可查看设置。选择名称不会启动任务。运行时按 **F8** 可暂停或中止，Esc 留给游戏。

**首次运行每日任务前**，请核对「按预算清体力」。该选项首次默认关闭，之后记住上次勾选。开启后按余额刷整份，默认上限 210 点。只想领奖时，请同时关闭清体力、咖啡工坊补活跃和绿色消耗品补活跃。

![日常一条龙的任务列表、体力预算和领取选项](../images/daily.png)

## 设置与更新

「设置」可更换主题、指定游戏启动器和关闭启动检查。HTTP 安装版和便携版可在「关于」检查更新。升级前请先备份个人配置，迁移步骤见[常见问题](faq.md)。

[完整使用说明](https://github.com/Els00Qan/ok-sp/blob/main/使用说明.md) · [版本记录](https://github.com/Els00Qan/ok-sp/blob/main/CHANGELOG.md) · [OK-sp反馈群](https://qm.qq.com/q/58wjnODNQI)
