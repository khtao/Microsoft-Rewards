"""Microsoft Rewards 桌面助手（社区独立、非官方项目）。

按功能分成四个一级包，包内不再有二级目录：

* ``core`` —— 配置、只读解析、本地数据、账户、同步状态、通知与日志；
* ``automation`` —— 浏览器自动化、拟人行为、活动卡片与搜索；
* ``ui`` —— 唯一 Qt Widgets 界面、主题、控件与账户页；
* ``runtime`` —— 应用控制器、托盘调度与启动器。
"""
from rewards_assistant.core.config import APP_TITLE, APP_VERSION

__all__ = ["APP_TITLE", "APP_VERSION"]
__version__ = APP_VERSION
