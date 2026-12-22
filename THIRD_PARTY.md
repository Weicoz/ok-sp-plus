# 第三方组件与致谢

OK-SP 是独立维护的《白银之城》辅助工具。项目使用下列组件，相关代码、资源和许可归原作者或权利人所有。

| 组件 | 用途 | 来源与说明 |
| --- | --- | --- |
| [SilverWiki 白银之城非官方中文数据库](https://silverwiki.pages.dev/) | 角色、外观、物品、技能和旅馆选卡匹配 | 感谢 SilentAutumn（一曲清秋_Autumn）整理资料。离线索引保存编号、名称、分类、培养关联、头像特征和技能图标轮廓。原图和完整说明仅用于本地整理，游戏图像归原权利人所有。技能摘要与选卡优先级由 OK-SP 整理。 |
| [Gloaming02/silverpalace-auto](https://github.com/Gloaming02/silverpalace-auto) | 红藤秘弈补牌推演与末手决策参考 | 参考[策略设计](https://github.com/Gloaming02/silverpalace-auto/tree/4adeadae3c4447825361ec185c0d352c5e1f01ca)，由 OK-SP 独立实现。 |
| [comtypes](https://github.com/enthought/comtypes) | Windows 本机子会话控件 | MIT License |
| [ok-script](https://ok-script.com/) | Windows 窗口采集、子会话视图 | 便携包的 `data/repo/ok` 中保留了所用的 Python 源文件。参见[上游项目](https://github.com/ok-oldking/ok-script)和[上游许可](ok-script-LICENSE.txt)。 |
| [sp-auto-coffee](https://github.com/Qian0318/sp-auto-coffee/tree/791d6eed83a13ca7440b05364acecd72e549517f) | 咖啡工坊识别与控制 | 保留[原说明](spcoffee/README.md)与 [MIT 许可](spcoffee/LICENSE)，调整包内导入，增加选中标记复核接口，窗口和输入由 `coffee.py` 接管。 |
| [PySide6](https://doc.qt.io/qtforpython-6/) 和 [Fluent Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) | 桌面图形界面 | 使用 Python 绑定和可替换的独立动态库。 |
| [OpenCV](https://opencv.org/)、[NumPy](https://numpy.org/)、[OpenVINO](https://github.com/openvinotoolkit/openvino)、[OnnxOCR](https://pypi.org/project/onnxocr-ppocrv5/) | 图像处理、中文文字识别及本地推理 | 所用运行环境的版本记录在项目源码中的 `requirements.txt`，便携包的组件和随附许可保存在 `data/python`。 |
| [OK-WW](https://github.com/ok-oldking/ok-wuthering-waves) | 任务组织、移动及交互提示核对 | 参考 [BaseWWTask](https://github.com/ok-oldking/ok-wuthering-waves/blob/b382a7f53999c4ed53590706864e0550e501aca4/src/task/BaseWWTask.py) 的设计思路，由 OK-SP 独立实现。 |
| [OK-NTE](https://github.com/BnanZ0/ok-nte) | 旅馆找门与巡游回放 | 参考[移动方向判断](https://github.com/BnanZ0/ok-nte/blob/7b768a55762e8600037560328e6acbce0b6cb205/src/tasks/mixin/MovementMixin.py)和[录制回放](https://github.com/BnanZ0/ok-nte/blob/7b768a55762e8600037560328e6acbce0b6cb205/src/tasks/RecordTask.py)的思路，由 OK-SP 独立实现。 |

界面中出现的游戏名称、角色和标志归相应权利人所有。识别模板用于定位游戏窗口中的控件。本仓库没有附带游戏客户端、账号数据或原始演示录像。

