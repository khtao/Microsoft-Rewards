# -*- coding: utf-8 -*-
"""独立登录页进程：不绑定账号、不注册单实例 IPC、不建主窗口。

只在「已经有账号在运行、用户又点了一次应用图标」时由启动器拉起。它只
显示 QQ 风格账号选择页；选中 / 新建账号后由 ``instances.launch_instance``
拉起（或经 IPC 唤醒）对应账号进程，本进程随即退出。
"""
from __future__ import annotations


def run_picker() -> int:
    from PySide6.QtWidgets import QApplication, QDialog

    from .. import instances
    from ..config import preferred_default_id
    from .account_picker import AccountPickerDialog
    from .modern import theme

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    theme.set_scheme("light")
    dlg = AccountPickerDialog(current_id=preferred_default_id())
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return 0
    ident, _auto = dlg.choice()
    if ident:
        # 账号已在运行 → 子进程连到它的 IPC 把窗口唤到前台后自行退出；
        # 账号没运行 → 直接进主界面（不做同步门）。
        instances.launch_instance(ident, gate="auto")
    return 0
