<div align="center">

<img src="icons/icon.png" alt="OK-SP" width="108">

# OK-SP · 白银之城助手

Windows x64 桌面助手，支持每日任务、历练、战斗辅助和小游戏。使用 [ok-script](https://github.com/ok-oldking/ok-script) 采集窗口，在本机识别游戏画面。助手界面可选简体中文和 English，游戏内建议使用简体中文。

[![Windows x64](https://img.shields.io/badge/Windows-x64-0078D4?logo=windows)](https://github.com/Els00Qan/ok-sp/releases)
[![标准版](https://img.shields.io/github/v/release/Els00Qan/ok-sp?label=标准版)](https://github.com/Els00Qan/ok-sp/releases/latest)
[![反馈](https://img.shields.io/github/issues/Els00Qan/ok-sp?label=问题反馈)](https://github.com/Els00Qan/ok-sp/issues)

**[下载最新正式版](https://github.com/Els00Qan/ok-sp/releases/latest)**　·　[使用说明](使用说明.md)　·　[进阶使用说明](进阶使用说明.md)　·　[自动合轴](自动合轴说明.md)　·　[更新记录](CHANGELOG.md)

[项目主页](https://ok-script.com/ok-sp/)　·　[反馈问题](https://github.com/Els00Qan/ok-sp/issues/new)　·　**[QQ 交流群](https://qm.qq.com/q/58wjnODNQI)**　`837651926`

</div>

> [!WARNING]
> OK-SP 是玩家维护的第三方工具，与《白银之城》官方无关。游戏内《公平运营声明》明确禁止第三方辅助、自动挂机和模拟操作，前后台使用都可能导致账号受限或封禁。请遵守游戏规则，勿在游戏中使用自动化功能。识别错误还可能造成误点击或消耗游戏资源。按 **F8** 可停止任务。

## 下载与安装

[打开最新版下载页](https://github.com/Els00Qan/ok-sp/releases/latest)，在 **Assets** 中任选一个 Windows x64 包，无需另装 Python。安装或更新前请完全退出 OK-SP。

| 下载哪个 | 文件名 | 启动与更新 |
| --- | --- | --- |
| **原生启动器安装版** · 首次安装推荐 | `*-setup-<版本>.exe` | 从桌面快捷方式打开 PyAppify 启动器，通过 Git 和 pip 更新。 |
| **HTTP 安装版** | `*-http-update.exe` | 使用同一款独立启动器，在助手内通过 GitHub 或 Mirror 酱更新。 |
| **便携版** · 推荐搭配 OK-Manager | `*-full-v<版本>.zip` | 完整解压到可写目录，双击 `ok-sp/ok-sp.exe`。在管家中关联该 EXE 所在目录。 |

三种包均可独立运行。双击 `ok-sp.exe` 打开 [PyAppify](https://github.com/ok-oldking/pyappify) 原生启动器，点击「启动应用」进入助手。「自动启动」控制启动器是否自动打开助手。`*-update.json` 供程序读取，Source code 压缩包供开发者使用。

<details>
<summary>其他下载渠道</summary>

如果 GitHub 下载较慢，可从 [百度网盘](https://pan.baidu.com/s/1bZzuUSgGQz5lQwk7iECnAQ?pwd=xy6b)（提取码 `xy6b`）或 [夸克网盘](https://pan.quark.cn/s/0c71b7b00bda) 免费下载正式版 HTTP 安装包，文件名为 `ok-sp-v<版本>.exe`。

[Mirror 酱下载](https://mirrorchyan.com/zh/projects?rid=ok-sp&source=ok-sp-github) 需要 CD-KEY。

</details>

### 首次使用

1. 核对安装来源和路径，再按 Windows 提示授予管理员权限。若安装器提示无法写入文件，点「中止」，完全退出旧版再重试。
2. 在「设置 → 游戏启动器」确认官方启动器路径，按需开启「随助手启动游戏」。建议使用简体中文、默认键位和窗口模式。助手默认将可调整的游戏窗口适配为 16∶9，最低 1280 × 720。到「窗口采集」点「仅识别一次」核对预览。
3. 在「任务」中选择手动任务，或启用触发任务后按 **F8**。任务运行时再按 **F8** 停止。**Esc** 留给游戏。

国际服请先手动登录、验证和选服。在「设置 → 游戏启动器」选择客户端，双开时到「子会话」绑定目标窗口。英文游戏画面支持部分剧情和开局引导。v0.2.29 起还可识别英文历练列表、部分地图和周本详情。完整日常、旅馆和小游戏请用简体中文。详见[区服与账号](进阶使用说明.md#区服与账号)。

<details>
<summary>使用 OK-Manager 启动与检查配置</summary>

在 [OK 脚本管家](https://github.com/ok-oldking/ok-manager/releases/latest) 中选择「白银之城 ok-sp（Els00Qan）」，关联含 `ok-sp.exe` 的便携版目录。先在这份助手中保存设置并退出，再从管家启动任务。

- 管家单次每日任务默认不清体力。需要沿用助手上限时，同时勾选「按预算清体力」和「管家沿用助手体力设置」。显式 `--budget 0` 始终跳过历练。
- 在便携版目录用 PowerShell 执行 `.\ok-sp.exe -t 1 --check-config`，可查看实际版本、配置位置和预算来源，不会启动任务。把 `1` 换成 `3` 可检查旅馆，换成 `5` 可检查已保存队列。
- 取消后不要先清队列。仅符合条件的同一零预算单项可保留进度续跑。涉及消费、授权或待核对账单时，先到「计划任务 → 资源与账单」核对。
- 红藤的「秘密线索」另算。红藤或队列加 `--no-shop` 后会跳过桌边购买和刷新，中断后继续同一任务也生效。

详见[管家任务、子会话与中断处理](进阶使用说明.md#管家与命令行)。

</details>

<details>
<summary>更新方式、下载源与版本回退</summary>

在「关于」检查更新。完整安装版使用原生启动器管理版本。HTTP 安装版和便携版可在「设置 → 应用启动器 → 版本管理」选择下载源、配置 Mirror 酱 CD-KEY 和 GitHub 更新代理。代理仅影响 GitHub 更新检查和下载。下载窗口会显示进度、已下载大小和实时速度。

HTTP 安装版和便携版可在新版启动器的「更改版本」或助手「关于」页选择 v0.2.15 起的兼容旧版。确认回退后，助手会从 GitHub 下载完整包并校验，安装前备份各会话设置。详见[助手更新与回退](使用说明.md#助手更新)。

</details>

## 主要功能

| 想做什么 | 对应功能 |
| --- | --- |
| 完成日常 | 登录、按培养目标刷历练、一键派遣、补活跃和领取奖励。清体力首次默认关闭，手动任务的两项补活跃默认开启。 |
| 辅助战斗 | 简化模式、自动循环和[自动合轴](自动合轴说明.md)。合轴只使用本地出招表，暂未开放社区功能。 |
| 跟随剧情 | 跟随任务标记、跳过剧情、开局引导辅助。跳过可能无法撤销，想看剧情请先关闭。 |
| 挑战希尔伯特旅馆 | 完整通关、首房周常或四层速刷。两种周常模式不领体力宝箱，详见[旅馆使用说明](使用说明.md#希尔伯特旅馆)。 |
| 经营咖啡工坊 | 日常营业或峰值营业。默认不领奖，只制作一局。开启领奖后按保留的空闲行程及实际账单执行。 |
| 玩红藤秘弈 | 只看建议、接手牌局或按角色逐关挑战。默认同色优先，可选高分稳过等策略。自动闯关会用秘密线索购物，和空闲行程预算分开计算。 |
| 安排多项任务 | 保存队列、设置循环与定时、恢复进度、查看分项消耗。详见[计划任务](使用说明.md#计划任务账单和恢复)和[多套方案与多账号](使用说明.md#多套方案与多账号)。 |

<details>
<summary>每日任务步骤、体力预算与界面预览</summary>

<img src="icons/daily.png" alt="标准版深色界面中的每日任务设置，清体力默认关闭" width="100%">

首次前往副本时，若只传送到附近的思维图钉，请手动跑到入口解锁快速移动。确认落地后连续 4 秒找不到入口，助手会在日志和托盘提醒。

按需勾选步骤。可从登录、小月卡、历练、地产协助、城中漫游、侦探行令或阶段计划中途接手。游戏已打开时可以关闭启动步骤。

| 步骤 | 处理内容 |
| --- | --- |
| 启动并进入游戏 | 优先接手已运行的游戏。需要验证、选服或不能确认账号时，请手动处理。可单独关闭小月卡自动领取。 |
| 按预算清体力 | 仅在开启后刷历练。按可用余额和本次上限取整份，每次最多 210 点。 |
| 一键派遣 | 可选。先领左上角地产收益，再打开右侧协助领取奖励并派遣。已有队伍时不召回。 |
| 领取日常奖励 | 历练和派遣后先点城中漫游已完成任务的「领取」，再领 20 至 100 点档位，按需补活跃，最后检查侦探行令和阶段计划。 |
| 补充活跃度 | 仅当活跃不足 100 且当日精力消耗不足 150 点时，按未完成任务最多使用 30 点空闲行程和 1 个绿色消耗品。可分别关闭。 |

> [!TIP]
> **首次默认关闭清体力，之后记住上次勾选。** 每份 30 点、上限 210 点时，余额 240 点最多刷 210 点，余额 120 点最多刷 120 点。助手不购买体力，费用或倍率无法核对时停止。详见[历练分类和预算](使用说明.md#历练分类和预算)。

</details>

<details>
<summary>查看旅馆、自动战斗和红藤秘弈的设置</summary>

<img src="icons/hotel.png" alt="希尔伯特旅馆的自动开战、推荐编队和点击延迟设置" width="100%">

<img src="icons/auto_combat.png" alt="自动战斗、化解和闪避设置" width="100%">
<img src="icons/vine.png" alt="红藤秘弈挑战模式和领奖设置" width="100%">

</details>

## 使用帮助

**切出游戏后还能继续吗？** 「窗口采集 → 后台运行」默认开启，游戏可能忽略后台消息。请勿最小化游戏。后台点击默认允许短暂移动鼠标并归位。详见[窗口与任务偏好](使用说明.md#窗口与任务偏好)。

**只有预览，没有操作？** 检查顶栏是否显示「仅识别」。完全退出旧实例，再从可信安装目录以管理员身份启动 `ok-sp.exe`。预览左下角的「UID 已隐藏」只遮挡预览副本，不影响识别。

**会改变游戏设置吗？** 简化模式首次核对时会开启辅助化解和四项进攻辅助，游戏保留修改。已自行配置可勾选「跳过首次核对」。旅馆从大世界启动时仍会单独核对。自动循环和自动合轴需要先手动关闭游戏内简化模式。

**提示「暂时卡住」怎么办？** 等待自动复核，或按 **F8** 停止。涉及账号、进程变化或账单时，请先核实再继续。详见[暂停、恢复与诊断](进阶使用说明.md#暂停恢复与诊断)。

**交接时会放弃奖励吗？** 计划队列默认保留未领的咖啡奖励和红藤失败奖励。两个跳过选项分别控制，均要求本次任务没有领奖预算或消耗。咖啡只在刚完成这局并直接交接时生效，红藤还需核实本次失败。恢复旧队列时请手动处理奖励。放弃后无法补领。详见[队列交接](使用说明.md#交接时保留或放弃奖励)。

<details>
<summary>从源码运行与测试</summary>

启动入口、管家配置和打包文件保留在根目录。

| 路径 | 内容 |
| --- | --- |
| [app.py](app.py) / [config.py](config.py) | 启动入口 / OK-Manager 任务编号 |
| [src/](src/) | 每日任务、旅馆、红藤秘弈、咖啡工坊、战斗与界面 |
| [assets/](assets/) | 画面识别模板、模型与索引（`.npz` / `.json`） |
| [tests/](tests/) | 离线测试与回放样本 |
| [tools/](tools/) | 索引构建、技能目录与实验脚本 |
| [docs/](docs/) | GitHub Pages 文档站源文件 |
| [icons/](icons/) | README 截图与图标 |
| [spcoffee/](spcoffee/) | 咖啡工坊子项目 |

在 Windows x64 安装 Python 3.12，于源码根目录打开 PowerShell，按顺序运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install --no-deps -r requirements.txt
.\.venv\Scripts\python -X utf8 app.py --self-test
.\.venv\Scripts\python -X utf8 -m unittest discover
.\.venv\Scripts\python -X utf8 app.py
```

依赖列在 `requirements.txt`。安装包与便携包通过 [pyappify-action](https://github.com/ok-oldking/pyappify-action) 构建。

</details>

## 💬 反馈与致谢

提交 [Issue](https://github.com/Els00Qan/ok-sp/issues/new) 时，请附上版本号、分辨率、任务名和复现步骤。截图请先遮挡 UID、角色名和个人路径，避免上传完整日志与账号信息。

感谢 [ok-script](https://github.com/ok-oldking/ok-script) 的窗口采集支持、[sp-auto-coffee](https://github.com/Qian0318/sp-auto-coffee) 的咖啡工坊实现，以及 [OK-WW](https://github.com/ok-oldking/ok-wuthering-waves) 和 [OK-NTE](https://github.com/ok-oldking/ok-nte) 的界面及任务组织参考。详见[第三方组件说明](THIRD_PARTY.md)。
