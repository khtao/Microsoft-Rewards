# -*- coding: utf-8 -*-
"""点击后核验的纯逻辑：任务匹配、积分增长、补点决策与只读抓取。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from rewards_assistant.automation import activity_verify as av
from rewards_assistant.core.readonly_report import Card, Group, Report
from rewards_assistant.core.session import PageResult

ROOT = Path(__file__).resolve().parents[1]


def _task(name, *, key="", offer_id="", raw_name=""):
    return SimpleNamespace(name=name, raw_name=raw_name, key=key,
                           offer_id=offer_id, complete=False,
                           points_max=10, points_earned=0, link="")


def _card(name, *, completed=False, earned=0, points=10,
          offer_id="", section="daily"):
    return Card(name=name, description="", section=section, points=points,
                earned=earned, completed=completed, source="rsc",
                offer_id=offer_id)


def _report(cards, *, today=10, available=100):
    return Report(
        points={"today": today, "available": available, "claimable": 0},
        groups=[Group(key="daily", label="每日活动", items=cards)],
    )


def _state(cards, *, today=10, available=100, ok=True, reason=""):
    return av.OfficialState(_report(cards, today=today, available=available),
                            ok, reason)


# ---------------------------------------------------------------- 积分变化

def test_points_delta_prefers_page_today_over_balance():
    state = _state([], today=25, available=900)
    assert av.points_delta({"today": 10, "available": 880}, state.points) == \
        (15, "today")
    assert av.points_delta({"today": None, "available": 880}, state.points) == \
        (20, "available")


def test_points_delta_handles_missing_values_and_redemption():
    assert av.points_delta(None, {}) == (None, "")
    assert av.points_delta({"today": 10}, {"today": None}) == (None, "")
    # 兑换扣分是余额净变化，不能当成「本轮获得积分」
    assert av.points_delta({"available": 900}, {"available": 850}) == \
        (-50, "available")


# ---------------------------------------------------------------- 任务卡匹配

def test_match_card_prefers_offer_id_over_title():
    cards = [_card("同名卡", completed=True, earned=10, offer_id="OFFER-B"),
             _card("同名卡", completed=False, offer_id="OFFER-A")]
    report = _report(cards)
    assert av.match_card(_task("同名卡", offer_id="OFFER-A"), report) is cards[1]
    assert av.match_card(_task("每日活动"), report) is None


def test_match_card_by_title_then_group_index():
    cards = [_card("必应首页测验", completed=True, earned=10),
             _card("拼图游戏")]
    report = _report(cards)
    assert av.match_card(_task("必应首页测验"), report) is cards[0]
    # 标题回填不上时按官方面板分组内顺序兜底
    assert av.match_card(_task("每日任务 2", key="dailyset:1"), report) is cards[1]
    assert av.match_card(_task("更多活动", key="more:9"), report) is None


def test_match_card_returns_none_without_report():
    assert av.match_card(_task("任意任务"), None) is None


# ---------------------------------------------------------------- 双重确认

def test_check_task_needs_completion_and_points_gain():
    done = _card("测验", completed=True, earned=10)
    undone = _card("拼图")
    assert av.check_task(_task("测验"), _report([done]), 5).confirmed
    c = av.check_task(_task("测验"), _report([done]), 0)
    assert c.done and not c.paid and "积分未增长" in c.reason
    c = av.check_task(_task("拼图"), _report([undone]), 5)
    assert not c.done and not c.paid and "未完成" in c.reason
    c = av.check_task(_task("找不到"), _report([done]), 5)
    assert not c.confirmed and "未匹配" in c.reason
    # 积分口径读不到时，卡面得分仍可作为确认依据
    assert av.check_task(_task("测验"), _report([done]), None).confirmed


# ---------------------------------------------------------------- 补点决策

def test_decide_reclicks_keeps_original_order():
    tasks = [_task("每日活动", key="dailyset:0"),
             _task("拼图", key="dailyset:1"),
             _task("更多活动", key="more:0")]
    cards = [_card("每日活动", completed=True, earned=10),
             _card("拼图"), _card("更多活动", section="promo")]
    state = _state(cards, today=15)
    result = av.decide_reclicks(tasks, state, {"today": 5, "available": 100})
    assert result.delta == 10 and result.delta_key == "today"
    assert result.confirmed == 1
    assert [t.name for t in result.retry] == ["拼图", "更多活动"]
    assert [c.reason for c in result.checks][0] == "已完成且积分到账"


def test_decide_reclicks_reclicks_all_when_no_points_gained():
    tasks = [_task("每日活动"), _task("拼图")]
    cards = [_card("每日活动", completed=True, earned=10),
             _card("拼图", completed=True, earned=10)]
    result = av.decide_reclicks(tasks, _state(cards, today=5), {"today": 5})
    assert result.confirmed == 0
    assert [t.name for t in result.retry] == ["每日活动", "拼图"]


def test_negative_delta_is_unusable_not_evidence_of_no_gain():
    """跨日归零 / 兑换扣分会让全局差值为负，不能据此全量补点。"""
    done = _card("测验", completed=True, earned=10)
    # 页面「今日积分」被 UTC 换日归零
    c = av.check_task(_task("测验"), _report([done], today=0), -50)
    assert c.confirmed and "积分到账" in c.reason
    result = av.decide_reclicks([_task("测验")],
                                _state([done], today=0), {"today": 50})
    assert result.delta == -50 and result.confirmed == 1 and result.retry == []
    # 可用余额被兑换扣分，同样不把已完成卡当成没到账
    result = av.decide_reclicks([_task("测验")],
                                _state([done], available=850),
                                {"available": 900})
    assert result.delta == -50 and result.confirmed == 1


def test_card_gain_is_diagnostic_not_a_bypass_of_zero_delta():
    """积分口径可信但零增长时，逐卡增量只用于诊断，仍保守补点。"""
    done = _card("测验", completed=True, earned=10)
    # 基线里两张卡都未得分；当前「测验」卡面得分 10
    base_report = _report([
        _card("测验", completed=False, earned=0),
        _card("拼图", completed=False, earned=0)], today=5, available=100)
    baseline = av.OfficialState(base_report, True, "")
    state = _state([done, _card("拼图")], today=5, available=100)
    result = av.decide_reclicks([_task("测验"), _task("拼图")], state,
                                {"today": 5, "available": 100},
                                baseline_state=baseline)
    assert result.gains == 1, "逐卡增长数记进核验结果，便于排查记账延迟"
    assert result.delta == 0
    assert [c.reason for c in result.checks][0] == "任务已完成但卡面得分尚未计入积分"
    assert [t.name for t in result.retry] == ["测验", "拼图"]


def test_decide_reclicks_is_conservative_when_verification_unavailable():
    tasks = [_task("每日活动"), _task("拼图")]
    for state in (None, av.OfficialState(None, False, "会话暂时不可用")):
        result = av.decide_reclicks(tasks, state, {"today": 0})
        assert result.delta is None
        assert [t.name for t in result.retry] == ["每日活动", "拼图"]
        assert all(not c.confirmed and not c.done and not c.paid
                   for c in result.checks)


# ---------------------------------------------------------------- 只读抓取

def _fetcher(dash_html="dashboard-html", earn_html="earn-html"):
    class Fetcher:
        def fetch_many(self, paths):
            return {p: PageResult(path=p, ok=True, status=200,
                                  html=dash_html if p == "/dashboard" else earn_html,
                                  kind="ok")
                    for p in paths}
    return Fetcher()


def test_read_official_state_feeds_both_pages_to_report(monkeypatch):
    seen = {}

    def fake_build_report(dash, earn):
        seen["pages"] = (dash, earn)
        return _report([_card("测验", completed=True, earned=10)])

    monkeypatch.setattr(av, "build_report", fake_build_report)
    state = av.read_official_state(_fetcher())
    assert state.ok and seen["pages"] == ("dashboard-html", "earn-html")
    assert state.points["today"] == 10
    assert state.report.cards[0].completed


def test_read_official_state_degrades_without_raising(monkeypatch):
    class SignedOut:
        def fetch_many(self, paths):
            return {p: PageResult(path=p, ok=True, status=200, html="<html>登录</html>",
                                  kind="signed_out", signin_page=True)
                    for p in paths}

    assert av.read_official_state(SignedOut()).ok is False

    def boom(_fetcher):
        raise RuntimeError("network down")

    monkeypatch.setattr(av, "probe", boom)
    state = av.read_official_state(_fetcher())
    assert state.ok is False and "核验读取异常" in state.reason


def test_verification_module_is_readonly_and_jittered():
    src = (ROOT / "rewards_assistant" / "automation" /
           "activity_verify.py").read_text("utf-8")
    assert "VERIFY_WAIT_RANGE = (12.0, 20.0)" in src
    assert "MAX_ACTIVITY_PASSES = 3" in src
    assert "sync_once(" not in src and "upsert_tasks(" not in src
    assert "click_activity" not in src and "goto(" not in src
