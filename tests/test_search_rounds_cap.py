# -*- coding: utf-8 -*-
"""「至多 20 轮，根据任务进度，目前搜索 M 轮」的文本与行为一致性。

次数只有一个来源：min(ceil(搜索任务剩余积分 ÷ 3), 统一搜索轮数上限 20)。
设置页摘要与经典 ``for_pending()`` 共用 ``pending.planned_rounds()``，
显示值即执行值；不叠加全局硬顶、会员等级封顶或「至少 1 轮」保底。
轮数上限与拟人强度无关：低 / 中 / 高 三档一律 20 次。
"""
from __future__ import annotations

import inspect
from datetime import date
from pathlib import Path

from rewards_assistant.core.config import Settings
from rewards_assistant.core.pending import pending_desktop_rounds, planned_rounds
from rewards_assistant.automation.search_terms import POINTS_PER_SEARCH
from rewards_assistant.core.storage import Store
from rewards_assistant.ui.legacy import SearchRunner
from rewards_assistant.ui import viewmodel as vm

ROOT = Path(__file__).resolve().parents[1]
LEGACY_SRC = (ROOT / "rewards_assistant" / "ui" / "legacy.py").read_text("utf-8")
PENDING_SRC = (ROOT / "rewards_assistant" / "core" / "pending.py").read_text("utf-8")
VIEWMODEL_SRC = (ROOT / "rewards_assistant" / "ui" / "viewmodel.py").read_text("utf-8")
WIN_SRC = (ROOT / "rewards_assistant" / "ui" / "main_window.py").read_text("utf-8")
API_SRC = (ROOT / "rewards_assistant" / "automation" / "api.py").read_text("utf-8")

CAP = vm.SEARCH_ROUNDS


def _tasks(points_max: int, points_earned: int = 0, *, complete=False):
    return [dict(key="pc_search", name="今日 Bing 搜索", category="search",
                 points_max=points_max, points_earned=points_earned,
                 complete=complete, link="", offer_id="")]


def _prefs(choice: str) -> dict:
    p = dict(vm.UI_DEFAULTS)
    p["ui_search_level"] = choice
    p["ui_intensity_params"] = vm.intensity_profile(choice)
    return p


def _store(tmp_path, monkeypatch, points_max=60, points_earned=0):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    st = Store()
    day = date.today().isoformat()
    st.upsert_task(day, "pc_search", "今日 Bing 搜索", "搜索",
                   points_max, points_earned, False, False, "", "official", "", "")
    st.refresh_day(day)
    return st, day


# ---------------------------------------------------------------- 纯计算

def test_planned_rounds_is_min_of_need_and_cap():
    assert POINTS_PER_SEARCH == 3
    assert CAP == 20
    # 51 分需 17 次，20 次上限不截断；6 分需 2 次
    assert pending_desktop_rounds(_tasks(51)) == 17
    assert planned_rounds(_tasks(51), CAP) == 17
    assert planned_rounds(_tasks(6), CAP) == 2
    # 剩余积分不能整除 3 时向上取整，不丢掉尾巴
    assert pending_desktop_rounds(_tasks(7)) == 3
    assert pending_desktop_rounds(_tasks(1)) == 1
    # 上限是唯一封顶：60 分 → 20 次，100 分 → 34 次，统一取 20
    assert pending_desktop_rounds(_tasks(60)) == 20
    assert pending_desktop_rounds(_tasks(100)) == 34
    assert planned_rounds(_tasks(60), CAP) == 20
    assert planned_rounds(_tasks(100), CAP) == 20
    # 上限之外不再有 200 轮之类的全局硬顶
    assert planned_rounds(_tasks(100), 300) == 34
    # 无电脑搜索待办 / 已完成 / 非法上限都不启动
    assert planned_rounds([], CAP) == 0
    assert planned_rounds([dict(key="mobile_search", points_max=60,
                                points_earned=0, complete=False)], CAP) == 0
    assert planned_rounds(_tasks(60, 60, complete=True), CAP) == 0
    assert planned_rounds(_tasks(60), 0) == 0
    assert planned_rounds(_tasks(60), -5) == 0
    assert planned_rounds(_tasks(60), "bad") == 0


def test_repeat_cap_is_independent_of_intensity():
    assert [vm.repeat_cap(_prefs(c)) for c in ("低", "中", "高")] == [20, 20, 20]
    assert vm.repeat_cap({"ui_search_level": "不存在"}) == 20
    assert [p["repeat"] for p in
            (vm.intensity_profile(c) for c in ("低", "中", "高"))] == [20, 20, 20]


def test_summary_first_row_states_cap_and_current_rounds():
    mid = dict(vm.default_settings_summary(_prefs("中"), "zh", current_rounds=16))
    assert mid["搜索轮数"] == "至多 20 轮，根据任务进度，目前搜索 16 轮"
    low = dict(vm.default_settings_summary(_prefs("低"), "zh", current_rounds=20))
    assert low["搜索轮数"] == "至多 20 轮，根据任务进度，目前搜索 20 轮"
    high = dict(vm.default_settings_summary(_prefs("高"), "zh", current_rounds=12))
    assert high["搜索轮数"] == "至多 20 轮，根据任务进度，目前搜索 12 轮"
    done = dict(vm.default_settings_summary(_prefs("中"), "zh", current_rounds=0))
    assert done["搜索轮数"] == "至多 20 轮，根据任务进度，目前搜索 0 轮"
    en = dict(vm.default_settings_summary(_prefs("中"), "en", current_rounds=7))
    assert en["Search rounds"] == (
        "Up to 20 rounds, 7 planned now based on task progress")
    # 其余 4 行仍是档位参数，不受统一轮数影响
    assert high["单轮耗时"] == "24–40 秒"
    assert low["单轮耗时"] == "10–18 秒"


# ---------------------------------------------------------------- 行为一致

def test_for_pending_uses_the_same_planned_rounds(tmp_path, monkeypatch):
    st, day = _store(tmp_path, monkeypatch, 60, 0)
    settings = {"repeat": 20, "level": 2}          # 统一 20 次
    p = SearchRunner.for_pending(st, settings)
    assert p is not None and p["repeat"] == 20
    assert p["repeat"] == planned_rounds(list(st.tasks_of_day(day)),
                                         vm.repeat_cap(_prefs("中")))


def test_cap_is_the_only_limit_when_more_rounds_are_pending(tmp_path, monkeypatch):
    """100 分剩余需要 34 次，但统一轮数上限 20 是唯一封顶。"""
    st, day = _store(tmp_path, monkeypatch, 100, 0)
    assert pending_desktop_rounds(list(st.tasks_of_day(day))) == 34
    for level in (1, 2, 3):
        assert SearchRunner.for_pending(st, {"repeat": 20, "level": level})["repeat"] == 20
    # 用户自定义上限不受强度联动影响，也不被任何全局硬顶截断
    assert SearchRunner.for_pending(st, {"repeat": 100, "level": 3})["repeat"] == 34


def test_rounds_follow_remaining_points(tmp_path, monkeypatch):
    """同一强度下，次数只随剩余积分收敛：60 分→20，51 分→3。"""
    st, day = _store(tmp_path, monkeypatch, 60, 0)
    for earned, expected in ((0, 20), (9, 17), (30, 10), (51, 3), (54, 2)):
        st.set_task_complete(day, "pc_search", earned >= 60)
        st.upsert_task(day, "pc_search", "今日 Bing 搜索", "搜索",
                       60, earned, earned >= 60, False, "", "official", "", "")
        st.refresh_day(day)
        tasks = list(st.tasks_of_day(day))
        shown = dict(vm.default_settings_summary(
            _prefs("中"), "zh",
            current_rounds=planned_rounds(tasks, vm.repeat_cap(_prefs("中")))))
        p = SearchRunner.for_pending(st, {"repeat": 20, "level": 2})
        assert f"目前搜索 {expected} 轮" in shown["搜索轮数"], shown
        assert p is not None and p["repeat"] == expected, (earned, p)


def test_user_examples_with_unified_cap(tmp_path, monkeypatch):
    """统一上限 20 次：剩 51 分 → 17 次；剩 6 分 → 2 次。"""
    cap = vm.repeat_cap(_prefs("中"))
    assert cap == 20
    st, day = _store(tmp_path / "case51", monkeypatch, 51, 0)
    tasks = list(st.tasks_of_day(day))
    assert pending_desktop_rounds(tasks) == 17        # ceil(51 / 3)
    assert planned_rounds(tasks, cap) == 17           # min(17, 20)
    assert SearchRunner.for_pending(st, {"repeat": cap, "level": 2})["repeat"] == 17
    st2, day2 = _store(tmp_path / "case6", monkeypatch, 6, 0)
    tasks2 = list(st2.tasks_of_day(day2))
    assert pending_desktop_rounds(tasks2) == 2
    assert planned_rounds(tasks2, cap) == 2           # min(2, 20)
    assert SearchRunner.for_pending(st2, {"repeat": cap, "level": 2})["repeat"] == 2


def test_all_done_shows_zero_and_does_not_start(tmp_path, monkeypatch):
    st, day = _store(tmp_path, monkeypatch, 60, 60)
    st.set_task_complete(day, "pc_search", True)
    st.refresh_day(day)
    tasks = list(st.tasks_of_day(day))
    assert planned_rounds(tasks, 20) == 0
    shown = dict(vm.default_settings_summary(
        _prefs("中"), "zh", current_rounds=planned_rounds(tasks, 20)))
    assert shown["搜索轮数"] == "至多 20 轮，根据任务进度，目前搜索 0 轮"
    assert SearchRunner.for_pending(st, {"repeat": 20, "level": 2}) is None


def test_switching_intensity_never_changes_repeat(tmp_path, monkeypatch):
    """切强度 → 只写节奏参数；search_panel.repeat 恒为 20。"""
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    s = Settings()
    for choice in ("低", "中", "高", "低"):
        s.update(vm.pref_to_settings(vm.settings_values(s), "ui_search_level", choice))
        v = vm.settings_values(s)
        assert vm.repeat_cap(v) == 20
        assert s.get("search_panel")["repeat"] == 20
    # 用户自定义过轮数时，切档同样不覆盖
    s.update(vm.pref_to_settings(vm.settings_values(s), "ui_repeat", 7))
    s.update(vm.pref_to_settings(vm.settings_values(s), "ui_search_level", "高"))
    assert s.get("search_panel")["repeat"] == 7


# ---------------------------------------------------------------- 接线契约

def test_for_pending_calls_shared_planned_rounds():
    assert "planned_rounds(tasks, p.get(\"repeat\", 20))" in LEGACY_SRC
    assert "from rewards_assistant.core.pending import planned_rounds" in LEGACY_SRC


def test_unified_rounds_is_documented_in_sources():
    assert "SEARCH_ROUNDS = 20" in VIEWMODEL_SRC
    assert "repeat: int = 20" in API_SRC
    assert "repeat=20, level=2" in LEGACY_SRC
    assert "与拟人强度档位无关" in PENDING_SRC
    assert "params.pop(\"repeat\", None)" in VIEWMODEL_SRC


def test_no_other_round_limits_remain():
    """次数公式之外不再叠加任何夹逼 / 硬顶 / 保底。"""
    params = inspect.signature(planned_rounds).parameters
    assert list(params) == ["tasks", "cap"]
    assert "hard_limit" not in PENDING_SRC
    assert "min(200" not in LEGACY_SRC and "min(200" not in PENDING_SRC
    assert "min(200" not in VIEWMODEL_SRC
    assert "setRange(0, 1000000)" in LEGACY_SRC
    # 写入设置时不夹逼：超大值与 0 都原样落到 search_panel.repeat
    assert vm.pref_to_settings(vm.UI_DEFAULTS, "ui_repeat", 300)[
        "search_panel"]["repeat"] == 300
    assert vm.pref_to_settings(vm.UI_DEFAULTS, "ui_repeat", 0)[
        "search_panel"]["repeat"] == 0
    # 执行链路只把公式结果写回 repeat，不在别处二次夹逼
    assert 'p["repeat"] = repeat' in LEGACY_SRC
    assert "min(repeat" not in API_SRC and "max(repeat" not in API_SRC
    assert "repeat //" not in API_SRC and "repeat %" not in API_SRC


def test_settings_page_computes_current_rounds_from_store():
    assert "from rewards_assistant.core.pending import planned_rounds" in WIN_SRC
    assert "def current_search_rounds(self) -> int:" in WIN_SRC
    assert "vm.repeat_cap(self.app.prefs)" in WIN_SRC
    assert "current_rounds=self.current_search_rounds()" in WIN_SRC
    # 首行长文本整行显示，不塞进两列网格
    assert "self.defaults_grid.addWidget(cell, 0, 0, 1, 2)" in WIN_SRC


def test_sync_refreshes_current_rounds():
    """每次同步后官方进度可能变了，摘要必须跟着刷新。"""
    block = WIN_SRC.split("def refresh_all")[1].split("def set_busy")[0]
    assert "refresh_defaults_summary()" in block
    assert "self.refresh()" in block


def test_hidden_classic_panel_label_says_cap():
    assert 'QLabel("搜索轮数上限")' in LEGACY_SRC
