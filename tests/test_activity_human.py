# -*- coding: utf-8 -*-
"""自动完成任务：浏览器静置 8~10 秒 + 全程拟人鼠标轨迹的回归。

用户报告的期望：有未完成的每日活动 / 日常任务时，打开浏览器后先等
8~10 秒再移动鼠标点卡片；移动鼠标一律带噪声（时间抖动、贝塞尔轨迹），
且噪声强度随设置里的拟人强度档位（低/中/高 = 1/2/3）变化。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from rewards_assistant.automation import activity_click as act
from rewards_assistant.automation import activity_worker as aw
from rewards_assistant.automation import human as hm

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 档位

def test_profiles_scale_mouse_noise_with_level():
    """三档的轨迹点数、点击前停顿、按下时长都严格递增。"""
    for key in ("steps", "pre_click", "press", "mouse"):
        values = [hm.PROFILES[level][key] for level in (1, 2, 3)]
        assert values[0][1] <= values[1][1] <= values[2][1], key
    assert [hm.PROFILES[level]["overshoot"] for level in (1, 2, 3)] == \
        [0.0, 0.22, 0.40]
    assert hm.PROFILES[1]["steps"][1] < hm.PROFILES[3]["steps"][0]


def test_human_level_is_clamped():
    assert hm.Human(level=0).level == 1
    assert hm.Human(level=9).level == 3
    assert hm.Human(level=2).p is hm.PROFILES[2]


# ---------------------------------------------------------------- 轨迹与抖动

class _Mouse:
    def __init__(self):
        self.moves = []
        self.events = []

    def move(self, x, y, **kw):
        self.moves.append((x, y))
        self.events.append("move")

    def down(self):
        self.events.append("down")

    def up(self):
        self.events.append("up")


def test_human_click_box_is_bezier_with_jittered_timing(monkeypatch):
    """轨迹不是直线，每步间隔有抖动，且鼠标位置在多次点击间连续。"""
    sleeps = []
    monkeypatch.setattr(hm.time, "sleep", lambda s: sleeps.append(s))
    mouse = _Mouse()
    page = SimpleNamespace(mouse=mouse)
    human = hm.Human(level=3, seed=7)
    box = {"x": 300, "y": 400, "width": 200, "height": 80}

    first = human.human_click_box(page, box)
    moves = len(mouse.moves)
    assert moves >= 20, "高档轨迹应有足够多的采样点"
    assert human.cursor == first
    assert mouse.events.count("down") == 1 and mouse.events.count("up") == 1
    assert len(sleeps) >= moves, "每步轨迹都应有一次抖动间隔"
    assert len({round(s, 3) for s in sleeps}) > 3, "间隔不能是固定值"

    # 中间点偏离起终点直线：贝塞尔控制点 + 手抖，不是 page.mouse.move 直线
    (x0, y0), (x1, y1) = mouse.moves[0], mouse.moves[-1]
    straight = [
        (x0 + (x1 - x0) * (i / (moves - 1)),
         y0 + (y1 - y0) * (i / (moves - 1)))
        for i in range(moves)
    ]
    deviations = [abs(px - sx) + abs(py - sy)
                  for (px, py), (sx, sy) in zip(mouse.moves, straight)]
    assert max(deviations) > 5, deviations

    # 第二次点击从上一次终点出发，不重新从窗口左上角瞬移
    before = len(mouse.moves)
    human.human_click_box(page, box)
    assert mouse.moves[before][0] == first[0]
    assert human.cursor is not None


def test_high_level_moves_more_than_low_level(monkeypatch):
    monkeypatch.setattr(hm.time, "sleep", lambda _s: None)
    counts = []
    for level in (1, 3):
        mouse = _Mouse()
        h = hm.Human(level=level, seed=11)
        h.human_click_box(SimpleNamespace(mouse=mouse),
                          {"x": 100, "y": 100, "width": 120, "height": 60})
        counts.append(len(mouse.moves))
    assert counts[1] > counts[0], counts


# ---------------------------------------------------------------- 卡片点击接入

def test_click_activity_uses_supplied_human(monkeypatch):
    calls = []

    class FakeHuman:
        def human_click_box(self, page, box):
            calls.append(("click_box", box))

    class Locator:
        def scroll_into_view_if_needed(self, **kw):
            calls.append(("scroll",))

        def bounding_box(self):
            return {"x": 10, "y": 20, "width": 100, "height": 50}

    monkeypatch.setattr(act, "locate_activity", lambda page, task: Locator())
    monkeypatch.setattr(act.time, "sleep", lambda _s: None)
    page = SimpleNamespace(mouse=_Mouse())
    assert act.click_activity(
        page, SimpleNamespace(name="目标卡片"), human=FakeHuman())
    assert calls[0] == ("scroll",)
    assert calls[1][0] == "click_box" and calls[1][1]["width"] == 100


def test_open_rewards_panel_clicks_trigger_with_human(monkeypatch):
    clicks = []

    class Trigger:
        def is_visible(self, **kw):
            return True

        def bounding_box(self):
            return {"x": 50, "y": 50, "width": 30, "height": 30}

    class Locators:
        def count(self):
            return 1

        def nth(self, _i):
            return Trigger()

        def locator(self, _css):
            return self

    class Page:
        def __init__(self):
            self.mouse = _Mouse()

        def goto(self, url, **kw):
            pass

        def wait_for_timeout(self, _ms):
            pass

        def locator(self, _css):
            return Locators()

    class FakeHuman:
        def human_click(self, page, target):
            clicks.append(target)
            return (0, 0)

    page = Page()
    # 直接走一次 TRIGGER 分支：第一个 selector 命中后立刻找到卡片
    monkeypatch.setattr(act, "_first_visible", lambda loc, maximum=8: Trigger())
    calls = {"n": 0}

    def has_task(page, tasks):
        calls["n"] += 1
        return calls["n"] > 1

    monkeypatch.setattr(act, "_has_task", has_task)
    assert act.open_rewards_panel(
        page, [SimpleNamespace(name="任务")], human=FakeHuman())
    assert len(clicks) == 1


# ---------------------------------------------------------------- 启动静置

def _run_worker(monkeypatch, *, tasks, level=2, stop=False,
                click_impl=None, stop_after_pause=None):
    """用全套桩件同步跑一次 worker.run()，不启动真实浏览器。

    ``click_impl(task, events)`` 可注入某次点击失败；``stop_after_pause``
    在第 N 次任务间隔时按下停止，用来验证第二遍也能被立刻打断。
    """
    events = []
    waits = []
    humans = []
    passed = []
    stats_out = []

    class FakePage:
        def goto(self, url, **kw):
            events.append(("goto", url))

        def wait_for_timeout(self, ms):
            events.append(("dom", ms))

    class FakeHuman:
        def __init__(self, level=2, **kw):
            humans.append(level)

        def human_click_box(self, page, box):
            pass

        def human_click(self, page, target):
            pass

    class Ctx:
        pages = [FakePage()]

        def close(self):
            pass

    class PW:
        def stop(self):
            pass

    def fake_start():
        class Starter:
            def start(self):
                return PW()
        return Starter()

    import playwright.sync_api as pw_api
    monkeypatch.setattr(pw_api, "sync_playwright", fake_start)
    monkeypatch.setattr(aw, "launch_automation_edge",
                        lambda *a, **k: (Ctx(), None))
    monkeypatch.setattr(aw, "find_edge_binary", lambda: "edge")
    monkeypatch.setattr(aw, "Human", FakeHuman)
    def fake_panel(page, ts, **kw):
        events.append(("panel", kw.get("bing_ready")))
        passed.append(kw.get("human"))
        return True

    monkeypatch.setattr(aw, "open_rewards_panel", fake_panel)

    def fake_click(page, task, **kw):
        passed.append(kw.get("human"))
        events.append(("click", task.name))
        return True if click_impl is None else click_impl(task, events)

    monkeypatch.setattr(aw, "click_activity", fake_click)
    monkeypatch.setattr(aw, "locate_activity", lambda page, task: object())

    worker = aw.ActivityWorker(tasks, browser_options={"level": level})

    def fake_pause(s):
        events.append(("pause", s))
        waits.append(s)
        if stop_after_pause is not None and len(waits) == stop_after_pause:
            worker.request_stop()

    monkeypatch.setattr(worker, "_pause", fake_pause)
    worker.completed.connect(lambda stats: stats_out.append(stats))
    if stop:
        worker.request_stop()
    worker.run()
    return waits, humans, passed, stats_out[0], events


def test_worker_waits_8_to_10_seconds_before_any_mouse_action(monkeypatch):
    waits, humans, passed, stats, _events = _run_worker(
        monkeypatch, tasks=[SimpleNamespace(name="每日活动")], level=3)
    # 第一个等待是 8~10 秒静置；第二个是两遍之间的任务间隔（5~10 秒）。
    assert len(waits) == 2, waits
    assert 8.0 <= waits[0] <= 10.0, waits
    assert waits[0] == stats["initial_wait"]
    assert all(5.0 <= w <= 10.0 for w in waits[1:]), waits
    assert stats["level"] == 3
    assert humans == [3], "拟人强度来自设置里的 level"
    assert passed and all(hasattr(p, "human_click_box") for p in passed)


def test_no_pending_cards_skips_initial_wait(monkeypatch):
    waits, _, _, stats, events = _run_worker(monkeypatch, tasks=[])
    assert waits == []
    assert "initial_wait" not in stats
    # 没有卡片时仍会尝试打开侧栏，但不会额外静置、也不预先导航
    assert stats["clicked"] == 0
    assert not any(e[0] == "goto" for e in events)
    assert ("panel", False) in events


def test_initial_wait_is_interruptible(monkeypatch):
    """停止按钮能打断 8~10 秒等待，不再继续点卡片。"""
    waits, _, _, stats, events = _run_worker(
        monkeypatch, tasks=[SimpleNamespace(name="每日活动")], stop=True)
    assert waits == [] and stats["stopped"] is True
    assert stats["clicked"] == 0
    assert not any(e[0] == "goto" for e in events)


def test_worker_enters_bing_home_before_pausing(monkeypatch):
    """打开浏览器 → 进 Bing 搜索主页 → 静置，且面板不再重复 goto。"""
    _waits, _, _, stats, events = _run_worker(
        monkeypatch, tasks=[SimpleNamespace(name="每日活动")])
    goto = [i for i, e in enumerate(events) if e[0] == "goto"]
    pause = [i for i, e in enumerate(events) if e[0] == "pause"]
    panel = [e for e in events if e[0] == "panel"]
    assert len(goto) == 1 and 8.0 <= stats["initial_wait"] <= 10.0
    assert goto[0] < pause[0], events
    assert events[goto[0]][1] == act.BING_ENTRY
    assert panel and panel[0][1] is True


def test_bing_ready_skips_duplicate_navigation(monkeypatch):
    class Page:
        def __init__(self):
            self.gotos = []

        def goto(self, url, **kw):
            self.gotos.append(url)

        def wait_for_timeout(self, _ms):
            pass

    page = Page()
    assert act.open_bing_home(page)
    assert page.gotos == [act.BING_ENTRY]
    page.gotos.clear()
    monkeypatch.setattr(act, "_has_task", lambda p, ts: True)
    assert act.open_rewards_panel(page, [], bing_ready=True)
    assert page.gotos == []


# ---------------------------------------------------------------- 两遍顺序打开

_TASKS = [SimpleNamespace(name=x) for x in ("每日活动", "拼图", "更多活动")]


def test_first_card_and_every_card_are_opened_again_in_original_order(monkeypatch):
    """首张卡片常被「预热点击」吞掉：按原顺序完整一遍后再同样顺序补一遍。"""
    _waits, _humans, _passed, stats, events = _run_worker(
        monkeypatch, tasks=_TASKS)
    order = [name for kind, name in events if kind == "click"]
    assert order == ["每日活动", "拼图", "更多活动"] * 2, order
    assert stats["passes"] == 2
    assert stats["clicks"] == 6 and stats["clicked"] == 3 == stats["total"]
    assert stats["missing"] == [] and stats["unconfirmed"] == []
    assert stats["error"] == ""


def test_second_pass_reopens_panel_and_keeps_gap_before_last_click(monkeypatch):
    """第二遍开始前重新打开侧栏；最后一次点击之后不再空等。"""
    waits, _, _, _stats, events = _run_worker(monkeypatch, tasks=_TASKS)
    panels = [e for e in events if e[0] == "panel"]
    assert len(panels) >= 2, "第二遍开头要重新打开侧栏"
    assert panels[0][1] is True, "第一遍沿用已静置好的搜索主页"
    assert panels[1][1] is not True, "第二遍重新导航后再打开侧栏"
    # 1 次初始静置 + (6 次点击 - 1) 次任务间隔
    assert len(waits) == 6, waits
    assert events[-1] == ("click", "更多活动"), "最后一次点击后不再空等"


def test_second_pass_skips_card_that_became_completed(monkeypatch):
    """第二遍找不到已完成的卡片时静默跳过，不误报「未找到」。"""
    def impl(task, events):
        nth = sum(1 for kind, name in events
                  if kind == "click" and name == task.name)
        return not (task.name == "拼图" and nth == 2)

    _, _, _, stats, events = _run_worker(
        monkeypatch, tasks=_TASKS, click_impl=impl)
    # 事件记的是「按原顺序打开」的尝试，两遍仍是同一顺序；失败的那次
    # 不计入实际点击次数，也不会被当成「未找到」误报。
    assert [n for k, n in events if k == "click"] == \
        ["每日活动", "拼图", "更多活动"] * 2
    assert stats["missing"] == [], "第一遍已点中的卡片不该算未找到"
    assert stats["clicked"] == 3 and stats["clicks"] == 5


def test_stop_interrupts_second_pass(monkeypatch):
    """两遍之间按下停止，第二遍不再继续点。"""
    _, _, _, stats, events = _run_worker(
        monkeypatch, tasks=_TASKS, stop_after_pause=4)
    order = [name for kind, name in events if kind == "click"]
    assert len(order) < 6, order
    assert stats["stopped"] is True
    assert stats["clicks"] == len(order)


def test_two_pass_policy_is_documented_in_source():
    src = (ROOT / "rewards_assistant" / "automation" / "activity_worker.py").read_text("utf-8")
    assert "ACTIVITY_PASSES = 2" in src
    assert 'f"再次打开第 {i} 项活动"' in src
    assert "clicked_indexes" in src


def test_initial_wait_range_is_documented_in_source():
    src = (ROOT / "rewards_assistant" / "automation" / "activity_worker.py").read_text("utf-8")
    assert "INITIAL_WAIT_RANGE = (8.0, 10.0)" in src
    assert 'self.progress.emit("正在等待页面稳定")' in src
    assert "open_bing_home(page" in src
    assert "bing_ready=bool(self.tasks)" in src
    assert "human=human" in src
    click = (ROOT / "rewards_assistant" / "automation" /
             "activity_click.py").read_text("utf-8")
    assert "if not bing_ready:" in click
