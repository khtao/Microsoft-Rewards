# -*- coding: utf-8 -*-
"""删除「定时运行」时间点不应跳到日历：焦点链 + 滚动位置的回归。

用户报告：点 03 定时运行卡片里某个时间胶囊的 × 后，设置页直接跳到
04 积分日历。根因是 × 按钮持有焦点，而槽里会重建整排胶囊并销毁该按钮，
Qt 把焦点转给 tab 链上下一个控件、QScrollArea 随之自动滚过去。修复：
删除键不进焦点链，且卡内控件重建后恢复删除前的滚动位置。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from rewards_assistant.core import autostart
from rewards_assistant.runtime.app import Application
from rewards_assistant.ui import main_window as mw
from rewards_assistant.ui.widgets import TimeChip

ROOT = Path(__file__).resolve().parents[1]
WIN_SRC = (ROOT / "rewards_assistant" / "ui" / "main_window.py").read_text("utf-8")
WIDGETS_SRC = (ROOT / "rewards_assistant" / "ui" / "widgets.py").read_text("utf-8")


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    state = {"on": False}
    monkeypatch.setattr(autostart, "is_enabled", lambda: state["on"])
    monkeypatch.setattr(autostart, "set_enabled",
                        lambda v: state.update(on=bool(v)) or True)
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance() or QApplication([])
    ctl = Application([])
    ctl.notifier = type("N", (), {"notify": lambda *a, **k: None,
                                  "attach": lambda *a, **k: None})()
    ctl._build_scheduler()
    ctl._ensure_window()
    win = ctl.window
    assert isinstance(win, mw.ModernMainWindow)
    win.show()
    yield ctl, win, qapp
    win.close()
    win.deleteLater()
    qapp.processEvents()


def _page(wired, times):
    ctl, win, qapp = wired
    win.set_pref("ui_schedule_times", list(times))
    win.show_settings()
    qapp.processEvents()
    return win.settings_page, win.settings_page._scroll.verticalScrollBar()


# ---------------------------------------------------------------- 焦点链

def test_chip_delete_button_never_takes_focus(qapp):
    chip = TimeChip("09:00")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton
    x = chip.findChild(QPushButton, "chipX")
    assert x is not None
    assert x.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert "setFocusPolicy(Qt.FocusPolicy.NoFocus)" in WIDGETS_SRC


def test_focus_policy_is_documented_near_chip_x():
    block = WIDGETS_SRC.split("class TimeChip", 1)[1].split("class DotsRow", 1)[0]
    assert "NoFocus" in block and "QScrollArea" in block


# ---------------------------------------------------------------- 行为

def test_clicking_chip_x_keeps_settings_page_and_scroll(wired):
    ctl, win, qapp = wired
    page, bar = _page(wired, ["09:00", "12:00", "18:00", "18:30"])
    pos = min(280, bar.maximum())
    bar.setValue(pos)
    qapp.processEvents()

    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtWidgets import QPushButton
    x = page.times_host.findChild(QPushButton, "chipX")
    assert x is not None
    QTest.mouseClick(x, Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
    QTest.qWait(30)
    qapp.processEvents()

    # 时间删掉了，但页面、滚动位置都不动
    assert win.prefs["ui_schedule_times"] == ["12:00", "18:00", "18:30"]
    assert win.stack.currentWidget() is page
    assert bar.value() == min(pos, bar.maximum())
    # 焦点没有落到下方「积分日历」区
    focus = qapp.focusWidget()
    for widget in (page.cal_seg, page.cal_nav, page.calendar):
        assert focus is not widget and (focus is None or not widget.isAncestorOf(focus))


def test_removing_last_chip_in_a_row_also_keeps_scroll(wired):
    """删到只剩一行胶囊时内容高度变化最大，仍要锚在原位置。"""
    ctl, win, qapp = wired
    page, bar = _page(wired, ["09:00", "12:00", "18:00", "18:30"])
    pos = min(300, bar.maximum())
    bar.setValue(pos)
    qapp.processEvents()
    win.remove_schedule_time("18:30")
    QTest_wait(qapp)
    assert win.prefs["ui_schedule_times"] == ["09:00", "12:00", "18:00"]
    assert win.stack.currentWidget() is page
    assert bar.value() == min(pos, bar.maximum())


def test_add_time_also_keeps_scroll(wired):
    ctl, win, qapp = wired
    page, bar = _page(wired, ["09:00"])
    pos = min(280, bar.maximum())
    bar.setValue(pos)
    qapp.processEvents()
    win.add_schedule_time()
    QTest_wait(qapp)
    assert len(win.prefs["ui_schedule_times"]) == 2
    assert bar.value() == min(pos, bar.maximum())


def QTest_wait(qapp):
    from PySide6.QtTest import QTest
    QTest.qWait(30)
    qapp.processEvents()


# ---------------------------------------------------------------- 接线契约

def test_scroll_anchor_is_wired_into_both_refresh_paths():
    assert "self._scroll = scroll" in WIN_SRC
    assert "def _restore_scroll(bar, pos: int)" in WIN_SRC
    body = WIN_SRC.split("def refresh_times", 1)[1].split("def set_calendar", 1)[0]
    assert "bar = self._scroll.verticalScrollBar()" in body
    assert "QTimer.singleShot(0, lambda: self._restore_scroll(bar, pos))" in body
    sync = WIN_SRC.split("def sync_from_settings", 1)[1].split("def current_search_rounds", 1)[0]
    assert "QTimer.singleShot(0, lambda: self._restore_scroll(bar, pos))" in sync
