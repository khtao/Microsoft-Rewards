"""在**同一个真实 Edge** 里完成一整轮自动任务：核验驱动的卡片补点 + 拟人搜索。

点击不再无条件跑固定两遍，而是：

    按原顺序点一轮 → 随机延时等官方记账 → 只读核验（任务完成态 + 今日/可用积分）
    → 只对「未完成或没见到积分」的卡片补点，最多 MAX_ACTIVITY_PASSES 遍。

核验走 ``activity_verify.read_official_state``：与点击共用同一份本机加密凭证的
纯 HTTP 只读两页，不写状态库、不弹核验中间态、不另开浏览器，也不与只读同步
争用 Playwright 会话。整轮（点击 + 搜索）结束后仍由 Application 统一同步一次
刷新积分与任务状态，界面只在这一次落库后变化。

为什么搜索必须留在这个线程
--------------------------
Playwright 同步 API 的对象绑定创建它的线程/greenlet，跨线程复用会直接报
"Cannot switch to a different thread"。旧实现里 ``ActivityWorker`` 点完卡片就关闭浏览器上下文并停止 Playwright，
随后 ``SearchWorker`` 再起一个全新的 Playwright 和 Edge —— 用户看到的就是
「浏览器关掉又重新打开」。

现在 ``pw`` / ``context`` / ``page`` 由本 worker 全程持有：点击阶段结束后把
同一个对象注入 ``api.run_human_search(context=..., page=...,
close_browser=False)``，在同一线程里续跑搜索；``finally`` 里才统一关闭浏览器
并清理临时 profile。整轮只有一次 Edge 启动、一次关闭。
"""
from __future__ import annotations

import random
import re
import threading

from PySide6.QtCore import QThread, Signal

from rewards_assistant.core import debug_log
from rewards_assistant.automation.human import Human
from rewards_assistant.automation.timing import jitter
from rewards_assistant.automation.activity_click import (click_activity, locate_activity,
                                    open_bing_home, open_rewards_panel)
from rewards_assistant.automation.activity_verify import (MAX_ACTIVITY_PASSES,
                    VERIFY_WAIT_RANGE, OfficialState, decide_reclicks,
                    read_official_state)
from rewards_assistant.automation.browser import (browser_error_hint, cleanup_automation_profile,
                      find_edge_binary, launch_automation_edge)


# 结构化搜索日志在主界面只显示一句简短中文：每种动作仍对应一条提示，
# 不把英文动作名、网址和带斜杠的原始参数带到圆环下的状态行。
# 有未完成的每日活动 / 日常任务时，浏览器打开后先转到 Bing 搜索主页，
# 页面 DOM 稳定后再静置 8~10 秒才动鼠标：让页面脚本、侧栏 iframe 与登录态
# 先稳定，也避免「窗口刚出现就立刻点卡片」这种一眼假的行为。
# 等待可被停止按钮打断。
INITIAL_WAIT_RANGE = (8.0, 10.0)

# 一轮点击后等多久再核验官方记账（毫秒级抖动，可被停止按钮打断）。
VERIFY_WAIT = VERIFY_WAIT_RANGE

_ACTION_HINTS = {
    "search_start": "正在搜索",
    "round_end": "本轮搜索完成",
    "keywords": "正在准备搜索词",
    "queries": "正在准备查询",
    "geo": "正在匹配地区",
    "browser": "正在启动浏览器",
    "browser_error": "浏览器启动失败",
    "context": "正在准备浏览器",
    "warn": "搜索出现提示",
    "abort": "正在停止搜索",
    "error": "搜索出错",
    "idle": "等待下一轮",
    "keep_open": "正在收尾",
    "run_error": "搜索失败",
}


class ActivityWorker(QThread):
    progress = Signal(str)
    completed = Signal(dict)

    def __init__(self, tasks, browser_options=None, gap_range=(5, 10),
                 search_params=None, verify_fn=None,
                 verify_wait_range=VERIFY_WAIT,
                 max_passes=MAX_ACTIVITY_PASSES, parent=None):
        super().__init__(parent)
        self.tasks = list(tasks)
        self.options = dict(browser_options or {})
        self.gap_range = gap_range
        # 非 None 时：点击阶段结束后在同一 context/page 内续跑拟人搜索。
        self.search_params = dict(search_params) if search_params else None
        # 只读核验器可注入，便于无网络/无浏览器时回归补点决策。
        self.verify_fn = verify_fn or read_official_state
        self.verify_wait_range = verify_wait_range
        self.max_passes = max(1, int(max_passes or 1))
        self._stop = threading.Event()

    def request_stop(self):
        self._stop.set()

    def _pause(self, seconds: float):
        # 停止操作可打断任务间等待，不依赖 GUI 线程。
        self._stop.wait(max(0, seconds))

    def _verify(self, phase: str) -> OfficialState:
        try:
            return self.verify_fn()
        except Exception as exc:
            debug_log.error("activity", "核验读取异常", exc=exc, phase=phase)
            return OfficialState(None, False, f"核验读取异常：{type(exc).__name__}")

    def _search_log(self, rec: dict) -> None:
        """把 run_human_search 的结构化日志转成简短中文状态行。"""
        action = str(rec.get("action", ""))
        detail = str(rec.get("detail", ""))
        if action == "search_start":
            m = re.search(r"第\s*(\d+)\s*/\s*(\d+)\s*次", detail)
            if m:
                self.progress.emit(
                    f"正在搜索，第 {m.group(1)} 项，共 {m.group(2)} 项")
        self.progress.emit(_ACTION_HINTS.get(action, "正在处理任务"))
        if action in ("error", "run_error", "browser_error"):
            debug_log.error("search", "拟人搜索运行异常", detail=detail)

    def _click_pass(self, page, pending, pass_no, *, stats, clicked_indexes,
                    positions, rng, human):
        """按原顺序点一遍 ``pending``；只有本遍才有补点名单，间隔逐次抖动。"""
        for n, task in enumerate(pending, 1):
            if self._stop.is_set():
                break
            i = positions[id(task)]
            name = task.name
            # 卡片可能在点击前一项后刷新或被导航走，重新进入官方界面查找。
            if locate_activity(page, task) is None:
                self.progress.emit("正在查找活动卡片")
                open_rewards_panel(
                    page, [task], stop=self._stop.is_set,
                    log=lambda _msg: self.progress.emit("正在查找活动卡片"),
                    rng=rng, human=human)
            if self._stop.is_set():
                break
            try:
                if not click_activity(page, task, rng=rng, human=human):
                    # 补点遍找不到通常是已完成、卡片变完成态，静默跳过；
                    # 从未点中过的才记为「未找到」。
                    if (i - 1) in clicked_indexes:
                        debug_log.debug("activity", "复点跳过已完成卡片",
                                        task=name, index=i,
                                        pass_no=pass_no)
                    else:
                        stats["missing"].append(name)
                        self.progress.emit(f"第 {i} 项未找到活动卡片")
                        debug_log.warn("activity", "未找到可点击的活动卡片",
                                       task=name, index=i)
                else:
                    stats["clicks"] += 1
                    clicked_indexes.add(i - 1)
                    stats["clicked"] = len(clicked_indexes)
                    self.progress.emit(
                        f"补点第 {i} 项活动" if pass_no > 1
                        else f"已点击第 {i} 项活动")
                    debug_log.debug("activity", "活动卡片已点击", task=name,
                                    index=i, pass_no=pass_no)
            except Exception as exc:
                stats["unconfirmed"].append(name)
                self.progress.emit(f"第 {i} 项操作失败，已跳过")
                debug_log.error("activity", "活动卡片点击异常", exc=exc,
                                task=name, index=i, pass_no=pass_no)
            # 本遍最后一次点击之后不再空等；遍与遍之间另有核验延时。
            if n < len(pending) and not self._stop.is_set():
                lo, hi = sorted(self.gap_range)
                self._pause(jitter(lo, hi, rng))

    def run(self):
        # clicked 是「被点中过的卡片数」（跨遍去重，界面显示 clicked/total）；
        # clicks 是实际成功点击次数；passes 是实际执行遍数，verified 是最后一次
        # 核验中「完成且积分到账」的卡片数，reclicks 是历轮安排补点的卡片名。
        stats = {"total": len(self.tasks), "clicked": 0, "clicks": 0,
                 "passes": 0, "verified": 0, "verify_rounds": 0,
                 "reclicks": [], "unverified": [], "verify_errors": [],
                 "points_delta": None, "points_delta_key": "",
                 "missing": [], "unconfirmed": [], "stopped": False,
                 "error": "", "search": None, "search_error": ""}
        clicked_indexes = set()
        positions = {id(t): i for i, t in enumerate(self.tasks, 1)}
        pw = context = page = None
        automation_snapshot = None
        try:
            from playwright.sync_api import sync_playwright
            options = self.options
            self.progress.emit("正在准备浏览器")
            if self._stop.is_set():
                return
            pw = sync_playwright().start()

            def browser_log(action, detail):
                # 原始启动细节写进运行日志，界面只显示简短中文。
                debug_log.info("browser", f"{action} {detail}")
                self.progress.emit("正在启动浏览器")

            context, automation_snapshot = launch_automation_edge(
                pw, user_data_dir=options.get("user_data_dir"), headless=False,
                edge_path=options.get("edge_path") or find_edge_binary(),
                proxy=options.get("proxy"), sandbox=options.get("sandbox"),
                flag_warning="on", verbose=False,
                log=browser_log,
            )
            page = context.pages[0] if context.pages else context.new_page()
            # 设置页的拟人强度档位（低/中/高 = 1/2/3）同时驱动卡片点击的
            # 轨迹点数、每步抖动、过冲概率与点击停顿；搜索阶段也读同一档位。
            level = max(1, min(3, int(options.get("level", 2) or 2)))
            human = Human(level=level)
            stats["level"] = level
            rng = random.Random()
            debug_log.debug("activity", "自动任务浏览器已启动",
                            tasks=len(self.tasks), intensity=level,
                            with_search=self.search_params is not None)

            # 点击前的积分基线：纯 HTTP 只读，不产生鼠标事件、不写库。
            baseline = None
            if self.tasks:
                self.progress.emit("正在读取积分基线")
                baseline = self._verify("点击前基线")
                stats["baseline_ok"] = bool(baseline.ok)
                if not baseline.ok:
                    debug_log.warn("activity", "积分基线未读到，按卡面得分判定",
                                   reason=baseline.reason)
                # 先把浏览器转到 Bing 搜索主页，等页面框架稳定后再静置
                # 8~10 秒；静置期间完全不移动鼠标、不点击。这样用户看到的是
                # 「进搜索主页 → 停一会儿 → 再动」，而不是窗口刚弹出来就干等。
                self.progress.emit("正在打开搜索主页")
                if not open_bing_home(page, stop=self._stop.is_set, rng=rng):
                    return
                if self._stop.is_set():
                    return
                wait_s = jitter(*INITIAL_WAIT_RANGE, rng)
                stats["initial_wait"] = wait_s
                self.progress.emit("正在等待页面稳定")
                debug_log.info("activity", "搜索主页已打开，静置后开始点击",
                               seconds=f"{wait_s:.3f}", intensity=level)
                self._pause(wait_s)
                if self._stop.is_set():
                    return
            self.progress.emit("正在打开活动页面")
            if not open_rewards_panel(
                    page, self.tasks, stop=self._stop.is_set,
                    log=lambda _msg: self.progress.emit("正在查找活动卡片"),
                    rng=rng, human=human, bing_ready=bool(self.tasks)):
                stats["error"] = "未找到活动卡片，请确认浏览器已登录相同账号"
                return

            # 首轮按 self.tasks 原顺序；之后每轮只对核验未确认的卡片补点，
            # 且仍保持它们在原列表中的相对顺序。
            pending = list(self.tasks)
            pass_no = 0
            while pending and pass_no < self.max_passes and not self._stop.is_set():
                pass_no += 1
                stats["passes"] = pass_no
                if pass_no > 1:
                    # 上一遍点完最后一张后页面可能已被导航走，回到搜索主页
                    # 重新打开侧栏，保证补点遍仍找得到卡片。
                    open_rewards_panel(
                        page, pending, stop=self._stop.is_set,
                        log=lambda _msg: self.progress.emit("正在查找活动卡片"),
                        rng=rng, human=human)
                debug_log.info("activity", "按核验结果打开活动卡片",
                               pass_no=pass_no, max_passes=self.max_passes,
                               tasks=len(pending))
                self._click_pass(page, pending, pass_no, stats=stats,
                                 clicked_indexes=clicked_indexes,
                                 positions=positions, rng=rng, human=human)
                if self._stop.is_set() or pass_no >= self.max_passes:
                    break

                # ---- 延时 → 核验 → 决定补点对象 ----
                self.progress.emit("正在等待官方记账")
                wait_s = jitter(*self.verify_wait_range, rng)
                stats.setdefault("verify_waits", []).append(round(wait_s, 3))
                self._pause(wait_s)
                if self._stop.is_set():
                    break
                self.progress.emit("正在核对任务与积分")
                state = self._verify(f"第 {pass_no} 遍后")
                stats["verify_rounds"] += 1
                result = decide_reclicks(
                    self.tasks, state,
                    baseline.points if baseline is not None else None,
                    baseline_state=baseline)
                stats["verified"] = result.confirmed
                stats["card_gains"] = result.gains
                stats["points_delta"] = result.delta
                stats["points_delta_key"] = result.delta_key
                stats["unverified"] = [c.task.name for c in result.checks
                                       if not c.confirmed]
                if not state.ok:
                    stats["verify_errors"].append(state.reason)
                debug_log.info("activity", "官方核验完成",
                               pass_no=pass_no, confirmed=result.confirmed,
                               retry=len(result.retry), delta=result.delta,
                               delta_source=result.delta_key,
                               card_gains=result.gains, ok=state.ok)
                for check in result.checks:
                    debug_log.debug("activity", "任务核验结论",
                                    task=check.task.name, done=check.done,
                                    paid=check.paid, reason=check.reason)
                self.progress.emit(
                    f"核验完成：确认 {result.confirmed}/{stats['total']} 项，"
                    f"待补点 {len(result.retry)} 项")
                pending = list(result.retry)
                stats["reclicks"].extend(t.name for t in pending)
                if not pending:
                    break
                # 核验结束到补点之间再留一个普通的拟人间隔。
                lo, hi = sorted(self.gap_range)
                self._pause(jitter(lo, hi, rng))

            if pending and pass_no >= self.max_passes:
                # 遍数用尽仍未确认：不无限补点，留给整轮结束后的统一同步核验。
                stats["unverified"] = [t.name for t in pending]
                debug_log.warn("activity", "达到补点上限，剩余项交由统一同步核验",
                               left=len(pending), passes=pass_no)

            # ---- 拟人搜索：复用同一个 context/page，绝不关掉再重开浏览器 ----
            if self.search_params is not None and not self._stop.is_set():
                self.progress.emit("正在开始搜索")
                debug_log.debug("activity", "在同一浏览器内续跑拟人搜索",
                                repeat=self.search_params.get("repeat"))
                from rewards_assistant.automation.api import run_human_search
                params = dict(self.search_params)
                params.update(
                    page=page, context=context, close_browser=False,
                    log_callback=self._search_log, stop_check=self._stop.is_set,
                    verbose=False,
                )
                try:
                    report = run_human_search(**params)
                    stats["search"] = {
                        "ok": report.ok_count, "fail": report.fail_count,
                        "clicked": report.clicked_count,
                        "seconds": report.total_seconds,
                    }
                    self.progress.emit(
                        f"已完成搜索，成功 {report.ok_count} 项")
                    debug_log.debug("activity", "拟人搜索完成",
                                    ok=report.ok_count, fail=report.fail_count,
                                    seconds=report.total_seconds)
                except Exception as exc:
                    stats["search_error"] = browser_error_hint(
                        f"{type(exc).__name__}: {exc}")
                    self.progress.emit("搜索失败，请稍后重试")
                    debug_log.error("activity", "拟人搜索阶段异常", exc=exc)
        except Exception as exc:
            stats["error"] = browser_error_hint(f"{type(exc).__name__}: {exc}")
            debug_log.error("activity", "自动任务运行异常", exc=exc,
                            tasks=len(self.tasks))
        finally:
            stats["stopped"] = self._stop.is_set()
            # 整轮（点击 + 搜索）结束后才关闭唯一的那份浏览器，并清理 profile。
            if context is not None:
                try:
                    context.close()
                except Exception as exc:
                    debug_log.warn("activity", "关闭浏览器 context 失败", exc=exc)
            if pw is not None:
                try:
                    pw.stop()
                except Exception as exc:
                    debug_log.warn("activity", "停止 Playwright 驱动失败", exc=exc)
            if automation_snapshot is not None:
                cleanup_automation_profile(automation_snapshot)
            self.completed.emit(stats)
