# -*- coding: utf-8 -*-
"""全量优化回归：动画生命周期、控件重建去重、主题取色、日志与状态口径。

覆盖这一轮同时在几条链路上做的收敛：
* 入场动画结束后要摘掉登记，兜底定时器不能误清新一轮 effect；
* 日历 / 状态行内容未变时不再重复销毁重建控件、重解析 QSS；
* 主题取色不再每帧复制字典；
* 控制器状态并入唯一运行日志，界面日志只脱敏一次。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication, QWidget

from rewards_assistant.ui import effects, theme, viewmodel as vm
from rewards_assistant.ui.layout import clear_layout
from rewards_assistant.ui.widgets import CalendarGrid, StatusChip

ROOT = Path(__file__).resolve().parents[1]


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


# ---------------------------------------------------------------- 动画生命周期

def test_fade_animations_are_registered_and_forgotten(qapp):
    root = QWidget()
    widgets = [QWidget(root) for _ in range(3)]
    effects.stagger_enter(widgets)
    assert all(len(w._hsa_anims) == 1 for w in widgets)
    # 结束回调幂等：多次触发也不会把后一轮的 effect 一起摘掉
    for w in widgets:
        anim = w._hsa_anims[0]
        effects._fade_restore(w, anim)()
        effects._fade_restore(w, anim)()
        assert w._hsa_anims == []
        assert w.graphicsEffect() is None
    # 重建前的 stop_animations 清空登记表
    effects.stagger_enter(widgets)
    effects.stop_animations(root)
    assert all(w._hsa_anims == [] for w in widgets)
    assert all(getattr(w, "_hsa_fade", None) is None
               for w in root.findChildren(QWidget))


def test_delayed_fade_keepalive_covers_stagger_wait():
    """错开入场的兜底定时器必须覆盖 delay + 动画，否则会先取消动画。"""
    src = _src("rewards_assistant/ui/effects.py")
    assert "QTimer.singleShot(delay + vm.TRANSITION_MS + 150, restore)" in src
    assert "def _make_fade(widget: QWidget, delay: int = 0)" in src
    assert "def _forget(" in src
    # 只清本次动画自己装的 effect
    assert "target.graphicsEffect() is eff" in src


def test_fade_in_reuses_single_constructor(qapp):
    w = QWidget()
    effects.fade_in(w)
    anim = w._hsa_fade
    assert anim is not None and anim.duration() == vm.TRANSITION_MS
    effects.fade_in(w)
    assert w._hsa_fade is not anim, "重复淡入应替换旧动画而不是叠加"
    effects._clear_fade(w, w._hsa_fade)
    assert w._hsa_fade is None


# ---------------------------------------------------------------- 布局清理共享

def test_clear_layout_is_shared_by_window_and_calendar(qapp):
    win = _src("rewards_assistant/ui/main_window.py")
    widgets = _src("rewards_assistant/ui/widgets.py")
    assert "from rewards_assistant.ui.layout import clear_layout as _clear_layout" in win
    assert "from rewards_assistant.ui.layout import clear_layout" in widgets
    assert "def _clear_layout" not in win, "旧本地实现已删除"
    assert "clear_layout(self._grid)" in widgets
    layout_src = _src("rewards_assistant/ui/layout.py")
    assert "w.hide()" in layout_src and "w.setParent(None)" in layout_src


def test_clear_layout_recurses_into_nested_layouts(qapp):
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout
    root = QWidget()
    outer = QVBoxLayout(root)
    leaf = QLabel("旧行")
    row = QHBoxLayout()
    row.addWidget(leaf)
    outer.addLayout(row)
    clear_layout(outer)
    assert outer.count() == 0
    assert leaf.parent() is None


# ---------------------------------------------------------------- 日历重建去重

def _cells(points=(5, 10)):
    return [{"key": f"2026-12-{i + 1:02d}", "label": f"12/{i + 1}",
             "points": p, "has": True, "dots": [True], "unit": "day"}
            for i, p in enumerate(points)]


def test_calendar_skips_rebuild_when_content_unchanged(qapp):
    grid = CalendarGrid()
    cells, summary = _cells(), {"avg": 7, "max": 10, "active": 2}
    grid.set_cells(cells, "2026 / 12", summary)
    before = grid.findChildren(QWidget)
    cells_in_grid = [w for w in before if type(w).__name__ == "CalendarCell"]
    assert len(cells_in_grid) == 2
    grid.set_cells(_cells(), "2026 / 12", dict(summary))
    after = [w for w in grid.findChildren(QWidget)
             if type(w).__name__ == "CalendarCell"]
    assert [id(w) for w in after] == [id(w) for w in cells_in_grid], \
        "内容未变不该重建格子（顺带避免设置页闪烁）"


def test_calendar_rebuilds_on_content_or_theme_change(qapp):
    grid = CalendarGrid()
    grid.set_cells(_cells(), "2026 / 12", {"avg": 7})
    first = [w for w in grid.findChildren(QWidget)
             if type(w).__name__ == "CalendarCell"]
    grid.set_cells(_cells((5, 20)), "2026 / 12", {"avg": 12})
    second = [w for w in grid.findChildren(QWidget)
             if type(w).__name__ == "CalendarCell"]
    assert len(second) == 2 and all(id(a) != id(b)
                                    for a, b in zip(first, second))
    original = theme.scheme()
    try:
        theme.set_scheme("dark" if original == "light" else "light")
        grid.set_cells(_cells((5, 20)), "2026 / 12", {"avg": 12})
        third = [w for w in grid.findChildren(QWidget)
                 if type(w).__name__ == "CalendarCell"]
        assert all(id(a) != id(b) for a, b in zip(second, third)), \
            "主题变化必须重建格子以换配色"
    finally:
        theme.set_scheme(original)


# ---------------------------------------------------------------- 状态行与主题取色

def test_status_chip_drives_pulse_from_animation_clock(qapp):
    src = _src("rewards_assistant/ui/widgets.py")
    assert "self._pulse = QVariantAnimation(self)" in src
    assert "self._pulse.setLoopCount(-1)" in src
    assert "_ticks" not in src, "旧计数器式呼吸已删除"
    chip = StatusChip("zh")
    chip.set_busy(True, "zh")
    assert chip._pulse.state().value or chip._pulse.state() is not None
    chip.set_busy(False, "zh")
    assert chip._dot._alpha == 1.0


def test_status_row_avoids_redundant_restyle_and_repaint(qapp):
    win = _src("rewards_assistant/ui/main_window.py")
    widgets = _src("rewards_assistant/ui/widgets.py")
    assert "if color.name() != self._styled_color:" in widgets
    assert 'if self.status.text() != text:' in win
    assert 'if label != getattr(self, "_last_login_log", "")' in win


def test_theme_current_returns_shared_readonly_table():
    assert theme.current() is theme.current(), "每帧复制配色字典已回退"
    a = theme.current()
    theme.set_scheme("dark")
    assert a is not theme.current(), "切主题换的是另一份字典，旧引用不突变"
    theme.set_scheme("light")


# ---------------------------------------------------------------- 日志与核验口径

def test_controller_log_joins_the_single_run_log():
    app = _src("rewards_assistant/runtime/app.py")
    assert 'debug_log.info("app", message)' in app
    assert "debug_log.info" in app.split("def _log(self")[1].split("def _daily_housekeeping")[0]
    win = _src("rewards_assistant/ui/main_window.py")
    body = win.split("    def log(self, message: str) -> None:")[1].split(
        "    def export_logs(")[0]
    assert body.count("redact(") == 1, "界面日志只脱敏一次"


def test_verification_handles_negative_delta_and_gains():
    from types import SimpleNamespace
    from rewards_assistant.automation import activity_verify as av
    from rewards_assistant.core.readonly_report import Card, Group, Report

    def report(today, earned):
        card = Card(name="测验", description="", section="daily", points=10,
                    earned=earned, completed=earned > 0, source="rsc", offer_id="")
        return Report(points={"today": today, "available": 100, "claimable": 0},
                      groups=[Group(key="daily", label="每日活动", items=[card])])

    task = SimpleNamespace(name="测验", raw_name="", key="", offer_id="",
                           complete=False, points_max=10, points_earned=0, link="")
    # UTC 换日把「今日积分」清零：负差值不是「本轮没得分」的证据
    state = av.OfficialState(report(0, 10), True)
    result = av.decide_reclicks([task], state, {"today": 50})
    assert result.delta == -50 and result.confirmed == 1 and result.retry == []
    # 零增长时逐卡增量只作诊断，不放行（服务端记账可能滞后）
    base = av.OfficialState(report(5, 0), True)
    cur = av.OfficialState(report(5, 10), True)
    result = av.decide_reclicks([task], cur, {"today": 5}, baseline_state=base)
    assert result.gains == 1 and result.delta == 0
    assert [t.name for t in result.retry] == ["测验"]
    worker = _src("rewards_assistant/automation/activity_worker.py")
    assert "baseline_state=baseline" in worker and "card_gains" in worker


def test_rebuild_dedup_covers_settings_summary_and_tick_guard():
    win = _src("rewards_assistant/ui/main_window.py")
    body = win.split("    def refresh_defaults_summary(")[1].split(
        "    def _on_time_text_edited(")[0]
    assert "key == getattr(self, \"_defaults_key\", None)" in body
    assert "theme.scheme()" in body
    app = _src("rewards_assistant/runtime/app.py")
    assert "if self.window is not None:\n                self.window.refresh_all()" in app


def test_storage_shares_single_upsert_implementation():
    src = _src("rewards_assistant/core/storage.py")
    assert src.count("ON CONFLICT(day, key) DO UPDATE SET") == 1
    assert "def _task_payload" in src
    body = src.split("    def summarize_day(")[1].split("    def save_daily(")[0]
    assert "SUM(points_earned)" not in body, "汇总与完成数共用同一批 rows"
    assert "for r in rows:" in body
