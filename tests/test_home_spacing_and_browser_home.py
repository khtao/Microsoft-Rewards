# -*- coding: utf-8 -*-
"""三项改动回归：主页纵向间距、页脚位置、自动任务先到 Bing 搜索主页再暂停。

对应需求：

* 缩小主界面各种控件的纵向间距；
* 「进度与积分以官网为准」文本挪到页面最下面；
* 自动完成任务打开浏览器后先转到 Bing 搜索主页、在主页上暂停，
  而不是浏览器刚起来就空白地停住。
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WIN = "rewards_assistant/ui/modern/main_window.py"
WIDGETS = "rewards_assistant/ui/modern/widgets.py"
CLICK = "rewards_assistant/activity_click.py"
WORKER = "rewards_assistant/activity_worker.py"
API = "rewards_assistant/api.py"


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("MS_REWARDS_INSTANCE", "default")
    from rewards_assistant import config, instances
    from rewards_assistant.config import Settings
    from rewards_assistant.storage import Store
    from rewards_assistant.ui.modern import theme
    from rewards_assistant.ui.modern.main_window import ModernMainWindow

    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    instances.ensure_current_meta()
    theme.set_scheme("light")
    w = ModernMainWindow(settings=Settings(), store=Store())
    yield w
    w.close()
    config._preferred_default_for.cache_clear()


# ---------------------------------------------------------------- 纵向间距

def test_home_main_layout_is_compact(window):
    lay = window.home.layout().itemAt(0).widget().widget().layout()
    # QScrollArea -> content -> QVBoxLayout
    assert lay is not None
    m = lay.contentsMargins()
    assert (m.left(), m.top(), m.right(), m.bottom()) == (14, 8, 14, 10)
    assert lay.spacing() == 7


def test_home_nested_vertical_spacing_is_compact(window):
    assert window.home.groups_lay.spacing() == 6
    assert window.home.task_card._content_lay.spacing() == 5
    src = _src(WIDGETS)
    assert "lay.setSpacing(5)" in src, "任务分组内各行也要收紧"


# ---------------------------------------------------------------- 页脚

def test_readonly_note_is_the_last_widget_on_the_page(window):
    home = window.home
    lay = home.layout().itemAt(0).widget().widget().layout()
    last = lay.itemAt(lay.count() - 1).widget()
    assert last is home.note, "「进度与积分以官网为准」必须是页面最下面的控件"
    assert lay.indexOf(home.note) > lay.indexOf(home.primary)
    assert lay.indexOf(home.note) > lay.indexOf(home.task_card)
    # 主按钮下面不再夹着说明文字：primary 的下一项就是任务卡
    assert lay.itemAt(lay.indexOf(home.primary) + 1).widget() is home.task_card


def test_readonly_note_still_follows_language(window):
    home = window.home
    old = home.note.text()
    assert old
    home.set_language("en")
    assert home.note.text() and home.note.text() != old


# ---------------------------------------------------------------- 浏览器第一站

class _FakePage:
    """记录页面操作顺序；不启动任何浏览器。"""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.url = ""

    def goto(self, url, **_kw):
        self.calls.append(("goto", url))
        self.url = url

    def wait_for_timeout(self, ms):
        self.calls.append(("wait", ms))


def test_open_bing_home_navigates_before_pausing():
    from rewards_assistant import activity_click as ac

    page = _FakePage()
    logs: list[str] = []
    assert ac.open_bing_home(page, log=logs.append) is True
    assert page.calls[0][0] == "goto", "浏览器打开后第一件事必须是导航"
    assert page.calls[0][1] == ac.BING_ENTRY
    assert "bing.com" in page.calls[0][1], "第一站必须是 Bing 搜索主页"
    assert page.calls[1][0] == "wait", "暂停必须发生在转到主页之后"
    assert any("Bing 搜索主页" in x for x in logs)


def test_open_bing_home_respects_stop():
    from rewards_assistant import activity_click as ac

    page = _FakePage()
    assert ac.open_bing_home(page, stop=lambda: True) is False
    assert page.calls == [], "收到停止就不该再打开页面"


def test_rewards_panel_does_not_navigate_twice_when_home_is_ready(monkeypatch):
    from rewards_assistant import activity_click as ac

    page = _FakePage()
    monkeypatch.setattr(ac, "_has_task", lambda _p, _t: True)
    assert ac.open_rewards_panel(page, [], home_ready=True) is True
    assert page.calls == [], "已落在 Bing 搜索主页时不应重复 goto / 等待"


def test_rewards_panel_keeps_legacy_path_without_home_ready(monkeypatch):
    from rewards_assistant import activity_click as ac

    page = _FakePage()
    monkeypatch.setattr(ac, "_has_task", lambda _p, _t: True)
    assert ac.open_rewards_panel(page, []) is True
    assert page.calls[0] == ("goto", ac.BING_ENTRY)
    assert page.calls[1][0] == "wait"


def test_worker_opens_browser_then_bing_home_then_panel():
    src = _src(WORKER)
    i_launch = src.index("launch_automation_edge(")
    i_home = src.index("open_bing_home(page,")
    i_panel = src.index("open_rewards_panel(page,")
    assert i_launch < i_home < i_panel
    assert "home_ready=True" in src
    assert "正在打开浏览器并转到 Bing 搜索主页" in src
    assert src.count("rng = random.Random()") == 1, "整轮共用一个随机源"


def test_human_search_navigates_home_before_keyword_preparation():
    src = _src(API)
    i_home = src.index("goto_home(main_page, ENGINES[\"bing\"], human, logger)")
    i_collect = src.index("pool, how = _collect(main_page)")
    assert i_home < i_collect, "抓热搜等准备之前必须先落到 Bing 搜索主页"
    assert "on_engine_domain(main_page, ENGINES[\"bing\"])" in src
    assert "已转到 Bing 搜索主页，暂停片刻后继续准备" in src


def test_activity_worker_opens_bing_home_before_any_pause(monkeypatch, qapp):
    """端到端桩：浏览器 → 转到 Bing 搜索主页 → 暂停 → 侧栏，无空白页等待。

    不启动真浏览器；用假 Playwright / 假页面记录调用顺序，验证「不是单纯
    打开浏览器就暂停」。
    """
    import sys
    import types

    from rewards_assistant import activity_click as ac
    from rewards_assistant import activity_worker as aw

    calls: list[tuple] = []

    class FakePage:
        def __init__(self) -> None:
            self.url = "about:blank"

        def goto(self, url, **_kw):
            calls.append(("goto", url))
            self.url = url

        def wait_for_timeout(self, ms):
            calls.append(("wait", ms))

    class FakeCtx:
        def __init__(self) -> None:
            self.pages = [FakePage()]

        def close(self):
            calls.append(("ctx.close",))

    class FakePW:
        def start(self):
            return self

        def stop(self):
            calls.append(("pw.stop",))

    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = lambda: FakePW()
    monkeypatch.setitem(sys.modules, "playwright.sync_api", mod)

    def fake_launch(_pw, **_kw):
        calls.append(("launch_edge",))
        return FakeCtx(), "snapshot"

    def fake_panel(_page, _tasks, **kw):
        calls.append(("panel", kw.get("home_ready")))
        return True

    monkeypatch.setattr(aw, "launch_automation_edge", fake_launch)
    monkeypatch.setattr(aw, "find_edge_binary", lambda: "edge")
    monkeypatch.setattr(aw, "cleanup_automation_profile", lambda *a, **k: None)
    monkeypatch.setattr(aw, "open_rewards_panel", fake_panel)

    w = aw.ActivityWorker([object()], search_params=None)
    progress: list[str] = []
    w.progress.connect(progress.append)
    w.completed.connect(lambda stats: calls.append(("completed", stats["clicked"])))
    w.run()

    launch_i = [i for i, c in enumerate(calls) if c[0] == "launch_edge"][0]
    goto_i = [i for i, c in enumerate(calls) if c[0] == "goto"][0]
    wait_i = [i for i, c in enumerate(calls) if c[0] == "wait"][0]
    panel_i = [i for i, c in enumerate(calls) if c[0] == "panel"][0]
    assert launch_i < goto_i < wait_i < panel_i
    assert calls[goto_i][1] == ac.BING_ENTRY
    assert "bing.com" in calls[goto_i][1]
    assert not any(c[0] == "wait" for c in calls[launch_i:goto_i]), \
        "浏览器打开后、转到主页之前不该有等待"
    assert calls[panel_i][1] is True, "侧栏阶段不能重复 goto 首页"
    assert any("Bing 搜索主页" in p for p in progress)
