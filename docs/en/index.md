# Install and set up OK-SP

OK-SP is an independent Windows assistant for Silver Palace. It recognizes the game window using images and Chinese OCR. The game interface must be in Simplified Chinese.

> **Account risk** · Silver Palace prohibits third-party automation and simulated input. Using these features can lead to restrictions or a ban. Follow the game rules and avoid automated play.

## Choose a package

Choose one file from the [latest stable release](https://github.com/Els00Qan/ok-sp/releases/latest). Each package includes Python and runs on Windows x64.

| File | When to choose it |
| --- | --- |
| `*-setup-VERSION.exe` | Recommended for the native PyAppify launcher. Updates via Git and pip. |
| `*-http-update.exe` | Native PyAppify launcher with updates from GitHub and MirrorChyan. |
| `*-full-vVERSION.zip` | Portable edition. Extract the archive into a writable folder, open `ok-sp/ok-sp.exe` and click “启动应用” in PyAppify. |

The stable HTTP installer is also available as `ok-sp-vVERSION.exe` on [Baidu](https://pan.baidu.com/s/1bZzuUSgGQz5lQwk7iECnAQ?pwd=xy6b) (code `xy6b`) and [Quark](https://pan.quark.cn/s/0c71b7b00bda). [MirrorChyan](https://mirrorchyan.com/zh/projects?rid=ok-sp) requires a CD key.

## Check the window preview

1. Open **窗口采集** (window capture). Use the default key bindings and a 16∶9 game window of at least 1280 × 720.
2. Select **仅识别一次** to check recognition once. Check the controls at both edges of the preview before continuing.
3. Select a task name to inspect its settings. During a task, **F8** pauses or stops it. Esc stays assigned to the game.

**Before running daily tasks**, check 按预算清体力 (spend stamina). It is off by default and remembers your last choice. When enabled, it uses whole runs up to a default limit of 210 stamina. To collect rewards only, turn off stamina spending and both activity options for coffee and green consumables.

![Daily task list, stamina budget and reward settings](../images/daily.png)

## Settings and updates

Open **设置** (settings) to change the theme, launcher or update checks. The HTTP and portable editions also offer manual checks under **关于** (about). Back up your preferences before upgrading. See the [FAQ](faq.md) for migration steps.

[Release history](https://github.com/Els00Qan/ok-sp/blob/main/CHANGELOG.md) · [QQ feedback group](https://qm.qq.com/q/58wjnODNQI) · [Report an issue](https://github.com/Els00Qan/ok-sp/issues/new)
