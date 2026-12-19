# -*- coding: utf-8 -*-
"""点击一轮后的官方核验：任务完成态 + 积分是否到账 → 只补点没确认的卡片。

与点击阶段共用**同一份本机加密凭证**（``session.default_fetcher`` 的纯 HTTP
只读两页），不启动第二个浏览器、不写状态库、不点击、不领积分，也不把核验的
中间态弹到主界面。页面真值由 ``readonly_report.build_report`` 解析；抓取与
纯判定分离，判定部分无需 Qt / 网络即可单测。

为什么要核验后再补点
--------------------
首个自动打开的卡片常常只是把侧栏 / 落地页拉起来，点击本身不计分；旧实现按
原顺序无条件再点一遍全部卡片，已完成的任务被重复打开。现在每遍点击后先等
官方记账，再读 /dashboard + /earn：一张卡只有「官方面板显示完成」且「本轮
积分确实到账（或卡面显示已得分）」才算确认，其余才进入补点名单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from rewards_assistant.automation.activity_click import task_titles
from rewards_assistant.core.readonly_report import Card, Report, build_report
from rewards_assistant.core.session import ALLOWED_PATHS, default_fetcher, probe

# 一轮点击后给服务端记账留出的随机延时（毫秒级抖动，可被停止按钮打断）。
VERIFY_WAIT_RANGE = (12.0, 20.0)
# 含首轮在内的最多点击遍数：首轮 + 最多两轮定向补点，防止核验始终读不到时
# 无休止地点下去。达到上限后剩余项交给整轮结束后的统一同步核验。
MAX_ACTIVITY_PASSES = 3

# 积分增长口径：页面「今日积分」优先，其次可用余额（兑换扣分时会是负值）。
_DELTA_KEYS = ("today", "available")


@dataclass(slots=True)
class OfficialState:
    """一次只读核验的结果；``ok=False`` 表示这次没读到可信的官方状态。"""

    report: Optional[Report] = None
    ok: bool = False
    reason: str = ""
    degraded: bool = False

    @property
    def points(self) -> dict:
        return dict(self.report.points) if self.report is not None else {}


@dataclass(slots=True)
class TaskCheck:
    """单张任务卡的核验结论。"""

    task: object
    card: Optional[Card]
    done: bool
    paid: bool
    reason: str

    @property
    def confirmed(self) -> bool:
        return self.done and self.paid


@dataclass(slots=True)
class Verification:
    state: Optional[OfficialState]
    checks: list = field(default_factory=list)
    retry: list = field(default_factory=list)
    delta: Optional[int] = None
    delta_key: str = ""
    gains: int = 0

    @property
    def confirmed(self) -> int:
        return sum(1 for c in self.checks if c.confirmed)


def read_official_state(fetcher=None) -> OfficialState:
    """只读抓两页并解析；任何异常都降级成 ``ok=False``，绝不影响点击主流程。"""
    try:
        status = probe(fetcher or default_fetcher())
    except Exception as exc:
        return OfficialState(None, False, f"核验读取异常：{type(exc).__name__}")
    if not status.can_sync:
        return OfficialState(None, False, status.reason)
    dash = status.pages.get(ALLOWED_PATHS[0])
    earn = status.pages.get(ALLOWED_PATHS[1])
    report = build_report(
        dash.html if dash is not None and dash.usable else "",
        earn.html if earn is not None and earn.usable else "",
    )
    if report.signed_out:
        return OfficialState(None, False, "会话不可用：页面识别为登录页")
    reason = "部分页面未读到，只采用能读到的字段" if report.degraded else ""
    return OfficialState(report, True, reason, report.degraded)


def _as_int(value) -> Optional[int]:
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def points_delta(baseline: Optional[dict], current: Optional[dict]) -> tuple[Optional[int], str]:
    """返回 (积分变化, 口径)；两页都读不到积分时为 ``(None, "")``。

    负值仍原样返回供运行日志/界面展示，但**不是**「本轮没得分」的证据：
    微软按 UTC 换日会让页面「今日积分」在 CST 清晨归零，兑换也会让可用
    余额下降。判定逻辑必须把负差值当成口径不可判定（见 ``check_task``）。
    """
    for key in _DELTA_KEYS:
        before = _as_int((baseline or {}).get(key))
        after = _as_int((current or {}).get(key))
        if before is not None and after is not None:
            return after - before, key
    return None, ""


def _norm(text) -> str:
    return "".join(str(text or "").split()).lower()


def match_card(task, report: Optional[Report]) -> Optional[Card]:
    """把本地待办任务对应到页面卡：offerId → 准确标题 → 分组内顺序。"""
    if report is None:
        return None
    cards = list(report.cards)
    offer_id = str(getattr(task, "offer_id", "") or "").strip()
    if offer_id:
        for card in cards:
            if str(card.offer_id or "").strip() == offer_id:
                return card

    # 核验匹配比页面定位宽松：短标题（如「拼图」）只要与卡面完全一致即可，
    # 互相包含只在标题足够长时启用，避免 2~3 字短名误配到别的卡片。
    titles = [_norm(t) for t in task_titles(task)]
    # task_titles 会过滤掉 <3 字的名称（页面定位防误点）；核验时把它们补回来。
    for raw in (getattr(task, "name", ""), getattr(task, "raw_name", "")):
        t = _norm(raw)
        if t and t not in titles and not t.startswith(("dailyset:", "more:")):
            titles.append(t)
    for card in cards:
        name = _norm(card.name)
        if not name:
            continue
        if any(t == name or (len(t) >= 4 and len(name) >= 4
                             and (t in name or name in t)) for t in titles):
            return card

    # 页面改版导致标题回填不上时，用官方面板分组内的原始顺序兜底。
    key = str(getattr(task, "key", "") or "")
    section = "daily" if key.startswith("dailyset:") else (
        "promo" if key.startswith("more:") else "")
    if not section:
        return None
    try:
        index = int(key.partition(":")[2])
    except ValueError:
        return None
    group = [c for c in cards if c.section == section]
    return group[index] if 0 <= index < len(group) else None


def card_gain(task, baseline: Optional[Report], report: Report) -> Optional[int]:
    """该卡卡面得分相对点击前基线的增量；基线不可读时返回 ``None``。"""
    if baseline is None:
        return None
    before = match_card(task, baseline)
    after = match_card(task, report)
    if before is None or after is None:
        return None
    return int(after.earned or 0) - int(before.earned or 0)


def check_task(task, report: Report, delta: Optional[int],
               gain: Optional[int] = None) -> TaskCheck:
    """双重确认：官方显示完成 + 本轮积分到账（卡面得分或积分增长）。

    ``delta`` 是全局积分差值，``gain`` 是这张卡相对基线的卡面得分增量：
    全局口径会被跨日归零、兑换扣分污染，逐卡增量能救回「全局 0 增长但
    这张卡确实得分」的情况；负的全局差值一律视为口径不可判定，而不是
    「本轮没得分」，避免把已完成卡片全量重新点一遍。
    """
    card = match_card(task, report)
    if card is None:
        return TaskCheck(task, None, False, False, "未匹配到官方任务卡")
    done = bool(card.completed) or (card.points > 0 and card.earned >= card.points)
    unusable = delta is None or delta < 0
    grew = gain is not None and gain > 0
    # card.earned 由页面 isCompleted / 完成徽章折算，是该卡得分的直接证据；
    # 积分口径可信且完全没有增长时，不把「完成」当成到账——卡面得分可能
    # 只是前端先渲染、服务端记账还没落，逐卡增量此时只用于诊断，不放行。
    paid = card.earned > 0 and (unusable or delta > 0)
    if not done:
        reason = "官方任务卡仍未完成"
    elif not paid:
        reason = ("任务已完成但卡面得分尚未计入积分" if grew
                  else ("任务已完成但本轮积分未增长"
                        if delta is not None and delta == 0
                        else "任务已完成但未读到得分"))
    else:
        reason = "已完成且积分到账"
    return TaskCheck(task, card, done, paid, reason)


def decide_reclicks(tasks: Sequence, state: Optional[OfficialState],
                    baseline_points: Optional[dict] = None,
                    baseline_state: Optional[OfficialState] = None) -> Verification:
    """决定补点对象：只返回未双重确认的任务，顺序与原始任务列表一致。

    核验不可用时保守地把全部任务列入补点（宁可多点一次，不可漏点），由运行器
    的遍数上限兜底；绝不把「读不到」翻译成「已完成」。``baseline_state`` 是
    点击前的只读快照，用来给每张卡提供得分增量的直接证据。
    """
    tasks = list(tasks)
    if state is None or not state.ok or state.report is None:
        checks = [TaskCheck(t, None, False, False,
                            state.reason if state is not None and state.reason
                            else "核验不可用，保守补点")
                  for t in tasks]
        return Verification(state, checks, list(tasks))
    delta, key = points_delta(baseline_points, state.points)
    baseline_report = (baseline_state.report
                       if baseline_state is not None and baseline_state.ok else None)
    gains = [card_gain(t, baseline_report, state.report) for t in tasks]
    checks = [check_task(t, state.report, delta, g)
              for t, g in zip(tasks, gains)]
    retry = [c.task for c in checks if not c.confirmed]
    return Verification(state, checks, retry, delta, key,
                        sum(1 for g in gains if g is not None and g > 0))
