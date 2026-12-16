"""在**同一个真实 Edge** 里完成一整轮自动任务：活动卡片点击 + 拟人搜索。

运行期间不做任何官方状态核验 / API 请求：点击即记为已操作，整轮活动 +
搜索全部结束后由 Application 统一同步一次并刷新界面。这既避免运行中与只读
同步争用会话，也避免把在线核验的中间态提示弹到主界面上。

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
from rewards_assistant.automation.browser import (browser_error_hint, cleanup_automation_profile,
                      find_edge_binary, launch_automation_edge)


# 结构化搜索日志在主界面只显示一句简短中文：每种动作仍对应一条提示，
# 不把英文动作名、网址和带斜杠的原始参数带到圆环下的状态行。
# 有未完成的每日活动 / 日常任务时，浏览器打开后先转到 Bing 搜索主页，
# 页面 DOM 稳定后再静置 8~10 秒才动鼠标：让页面脚本、侧栏 iframe 与登录态
# 先稳定，也避免「窗口刚出现就立刻点卡片」这种一眼假的行为。
# 等待可被停止按钮打断。
INITIAL_WAIT_RANGE = (8.0, 10.0)

# 首个自动打开的卡片常常只是把侧栏 / 落地页拉起来，点击本身不计分。
# 因此按原有顺序完整打开一遍后，再按同一顺序补开一遍：首张卡片至少被打开
# 两次，其余卡片的相对顺序完全不变，也不新增任何任务。
ACTIVITY_PASSES = 2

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
                 search_params=None, parent=None):
        super().__init__(parent)
        self.tasks = list(tasks)
        self.options = dict(browser_options or {})
        self.gap_range = gap_range
        # 非 None 时：点击阶段结束后在同一 context/page 内续跑拟人搜索。
        self.search_params = dict(search_params) if search_params else None
        self._stop = threading.Event()

    def request_stop(self):
        self._stop.set()

    def _pause(self, seconds: float):
        # 停止操作可打断任务间等待，不依赖 GUI 线程。
        self._stop.wait(max(0, seconds))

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

    def run(self):
        # clicked 是「被点中过的卡片数」（跨两遍去重，界面显示 clicked/total）；
        # clicks 是实际成功点击次数，passes 是遍数，便于运行日志排查首卡失效。
        stats = {"total": len(self.tasks), "clicked": 0, "clicks": 0,
                 "passes": ACTIVITY_PASSES, "verified": 0,
                 "missing": [], "unconfirmed": [], "stopped": False,
                 "error": "", "search": None, "search_error": ""}
        clicked_indexes = set()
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
            if self.tasks:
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
            # 两遍都严格按 self.tasks 的原顺序：第一遍逐张打开一遍，第二遍
            # 再从第一张开始按同样顺序补开一遍，解决首张卡片点了不计分的问题。
            total_steps = len(self.tasks) * ACTIVITY_PASSES
            step = 0
            for pass_no in range(1, ACTIVITY_PASSES + 1):
                if self._stop.is_set() or not self.tasks:
                    break
                if pass_no > 1:
                    # 上一遍点完最后一张后页面可能已被导航走，回到搜索主页
                    # 重新打开侧栏，保证第二遍仍按原顺序找得到卡片。
                    open_rewards_panel(
                        page, self.tasks, stop=self._stop.is_set,
                        log=lambda _msg: self.progress.emit("正在查找活动卡片"),
                        rng=rng, human=human)
                debug_log.info("activity", "按原顺序打开活动卡片",
                               pass_no=pass_no, passes=ACTIVITY_PASSES,
                               tasks=len(self.tasks))
                for i, task in enumerate(self.tasks, 1):
                    if self._stop.is_set():
                        break
                    step += 1
                    name = task.name
                    # 卡片可能在点击前一项后刷新或被导航走，重新进入官方界面查找。
                    if locate_activity(page, task) is None:
                        open_rewards_panel(
                            page, [task], stop=self._stop.is_set,
                            log=lambda _msg: self.progress.emit("正在查找活动卡片"),
                            rng=rng, human=human)
                    if self._stop.is_set():
                        break
                    try:
                        if not click_activity(page, task, rng=rng, human=human):
                            # 第二遍找不到通常是第一遍已点成、卡片变完成态，
                            # 静默跳过；从未点中过的才记为「未找到」。
                            if (i - 1) in clicked_indexes:
                                debug_log.debug("activity", "复点跳过已完成卡片",
                                                task=name, index=i,
                                                pass_no=pass_no)
                            else:
                                stats["missing"].append(name)
                                self.progress.emit(f"第 {i} 项未找到活动卡片")
                                debug_log.warn("activity", "未找到可点击的活动卡片",
                                               task=name, index=i)
                            continue
                        stats["clicks"] += 1
                        clicked_indexes.add(i - 1)
                        stats["clicked"] = len(clicked_indexes)
                        # 不做逐项核验：完成后统一同步一次再刷新积分与任务状态。
                        self.progress.emit(
                            f"再次打开第 {i} 项活动" if pass_no > 1
                            else f"已点击第 {i} 项活动")
                        debug_log.debug("activity", "活动卡片已点击", task=name,
                                        index=i, pass_no=pass_no)
                    except Exception as exc:
                        stats["unconfirmed"].append(name)
                        self.progress.emit(f"第 {i} 项操作失败，已跳过")
                        debug_log.error("activity", "活动卡片点击异常", exc=exc,
                                        task=name, index=i, pass_no=pass_no)
                    # 跨遍也有间隔，整轮最后一次点击之后不再等待。
                    if step < total_steps and not self._stop.is_set():
                        lo, hi = sorted(self.gap_range)
                        self._pause(jitter(lo, hi, rng))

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
