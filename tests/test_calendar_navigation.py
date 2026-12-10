# -*- coding: utf-8 -*-
"""积分日历只能查看过往积分：切换集合 = 有积分且非未来的月份。

完全没有积分的月份、以及未来月份一律不可切换到；两端按钮到边界禁用。
"""
from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from rewards_assistant.ui.modern import viewmodel as vm  # noqa: E402
from rewards_assistant.ui.modern.widgets import CalendarNav  # noqa: E402

TODAY = date(2026, 11, 13)
ROWS = [
    {"day": "2026-09-03", "points_earned": 50},
    {"day": "2026-10-30", "points_earned": 60},
    {"day": "2026-11-09", "points_earned": 275},
    {"day": "2026-11-14", "points_earned": 0},      # 无积分
    {"day": "2026-12-01", "points_earned": 300},    # 未来且有积分
    {"day": "2027-01-05", "points_earned": 10},     # 更远的未来
]
EXPECTED = ["2026-09", "2026-10", "2026-11"]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 13, 12, 0, 0)


def test_months_with_points_excludes_zero_and_future():
    assert vm.months_with_points(ROWS, TODAY) == EXPECTED
    assert vm.months_with_points([], TODAY) == []
    assert vm.months_with_points(
        [{"day": "2026-12-01", "points_earned": 300}], TODAY) == []


def test_month_view_never_lists_future_months():
    keys = [c["key"] for c in vm.calendar_months(ROWS, TODAY)]
    assert keys == EXPECTED


def test_month_nav_buttons_disable_at_both_ends(qapp):
    nav = CalendarNav()
    nav.set_state("2026 / 11", can_prev=True, can_next=False)
    assert nav.label.text() == "2026 / 11"
    assert nav.prev_btn.isEnabled() and not nav.next_btn.isEnabled()
    nav.set_state("2026 / 09", can_prev=False, can_next=True)
    assert not nav.prev_btn.isEnabled() and nav.next_btn.isEnabled()


def _window_with_history(monkeypatch, tmp_path):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    from rewards_assistant import config
    from rewards_assistant.config import Settings, db_path
    from rewards_assistant.storage import Store
    from rewards_assistant.ui.modern import main_window as mw

    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    store = Store()
    conn = sqlite3.connect(db_path())
    for r in ROWS:
        conn.execute(
            "INSERT OR REPLACE INTO daily(day, points_earned) VALUES(?, ?)",
            (r["day"], r["points_earned"]))
    conn.commit()
    conn.close()
    monkeypatch.setattr(mw, "datetime", _FrozenDatetime)
    win = mw.ModernMainWindow(settings=Settings(), store=store)
    return win


def test_window_opens_on_latest_past_month_with_points(qapp, monkeypatch, tmp_path):
    win = _window_with_history(monkeypatch, tmp_path)
    assert win._cal_months == EXPECTED
    assert win._cal_month_key == "2026-11"
    nav = win.settings_page.cal_nav
    assert nav.label.text() == "2026 / 11"
    assert nav.prev_btn.isEnabled() and not nav.next_btn.isEnabled()
    assert not nav.isHidden()                   # 默认周视图显示导航
    win.close()


def test_window_can_only_step_through_months_with_points(qapp, monkeypatch, tmp_path):
    win = _window_with_history(monkeypatch, tmp_path)
    win.step_calendar_month(-1)
    assert win._cal_month_key == "2026-10"
    assert win.settings_page.cal_nav.label.text() == "2026 / 10"
    win.step_calendar_month(-1)
    assert win._cal_month_key == "2026-09"      # 跳过无积分的 2026-08
    assert not win.settings_page.cal_nav.prev_btn.isEnabled()
    win.step_calendar_month(-1)                 # 边界外不再移动
    assert win._cal_month_key == "2026-09"
    win.step_calendar_month(1)
    assert win._cal_month_key == "2026-10"
    win.step_calendar_month(1)
    assert win._cal_month_key == "2026-11"
    win.step_calendar_month(1)                  # 不能切到未来的 2026-12
    assert win._cal_month_key == "2026-11"
    win.close()


def test_day_view_history_uses_selected_month(qapp, monkeypatch, tmp_path):
    win = _window_with_history(monkeypatch, tmp_path)
    win.prefs["ui_calendar_view"] = "日"
    win.step_calendar_month(-2)                 # -> 2026-09
    assert win._cal_month_key == "2026-09"
    assert win.settings_page.calendar._month_label.text().startswith("2026 / 09")
    labels = [w.text() for w in win.settings_page.calendar.findChildren(QLabel)]
    assert any("9/3" in t for t in labels), labels
    # 月视图列出全部有积分月份，导航条隐藏
    win.prefs["ui_calendar_view"] = "月"
    win.refresh_calendar()
    assert win.settings_page.cal_nav.isHidden()
    win.close()
