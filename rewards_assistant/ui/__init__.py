# -*- coding: utf-8 -*-
"""界面层：窗口、控件、主题、账户页与经典执行内核全部平铺在本包。

刻意不导入任何子模块，避免窗口与经典内核互相反向引用形成循环导入；
需要窗口类时显式 ``from rewards_assistant.ui.main_window import
ModernMainWindow``。
"""
