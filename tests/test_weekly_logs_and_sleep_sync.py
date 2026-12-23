# -*- coding: utf-8 -*-
"""按周日志（无冗余、一年保留）+ 休眠/唤醒瞬时同步错误的专项回归。

覆盖：
* 周文件名 = 该周周一至周日，跨周自然切到新文件，磁盘上不产生第二份日志；
* 结构化事件只经 debug_log.write_action 落一次；导出 zip 只有一个日志成员；
* 超时 / 429 / 5xx 判定为瞬时错误，不弹通知、不改登录状态、静默退避重试；
* 跨天唤醒有网络宽限，宽限期内自动同步不发请求，唤醒时不再 500ms 立即同步。
"""
from __future__ import annotations

import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from rewards_assistant.core import config, debug_log
from rewards_assistant.runtime import app as app_mod

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    debug_log._path_for.cache_clear()
    debug_log._ENABLED = None
    yield


# ---------------------------------------------------------------- 周分片命名

def test_week_log_name_is_monday_to_sunday_of_the_current_year_week():
    d = date(2026, 12, 23)                       # 周三
    start, end = config.week_bounds(d)
    assert (start.isoformat(), end.isoformat()) == ("2026-12-21", "2026-12-27")
    assert config.week_of_year(d) == 52
    assert config.week_log_name(d) == "2026-12-21_2026-12-27.log"
    assert config.WEEK_LOG_RE.match(config.week_log_name(d))
    assert config.log_path() == config.search_log_path() == config.week_log_path()


def test_crossing_week_boundary_switches_to_a_new_file(monkeypatch):
    class Clock:
        value = date(2026, 12, 27)               # 周日

        @classmethod
        def now(cls):
            return datetime.combine(cls.value, datetime.min.time())

    monkeypatch.setattr(config, "datetime", Clock)
    sunday = debug_log.debug_log_path()
    Clock.value = date(2026, 12, 28)            # 下周一
    monday = debug_log.debug_log_path()
    assert sunday.name == "2026-12-21_2026-12-27.log"
    assert monday.name == "2026-12-28_2027-01-03.log"
    assert sunday != monday
    assert config.WEEK_LOG_RE.match(monday.name)


def test_one_event_is_written_exactly_once_into_one_week_file():
    from rewards_assistant.automation.api import ActionLogger

    seen = []
    logger = ActionLogger(None, "sid1", verbose=False, callback=seen.append)
    logger("geo", "Guangzhou")
    logger("browser", "Edge 已启动", engine="bing")
    logger.close("ok")
    root = config.data_dir()
    files = list(root.glob("*.log"))
    assert len(files) == 1
    assert files[0] == debug_log.debug_log_path()
    text = files[0].read_text("utf-8")
    assert text.count("ACTION ") == len(seen) == 4
    assert text.count("Guangzhou") == 1
    assert not list(root.glob("*.jsonl")) and not (root / "run.log").exists()


def test_export_contains_only_the_single_week_log(qapp, monkeypatch, tmp_path):
    from rewards_assistant.ui import main_window as mw

    debug_log.info("ui", "导出前的一条记录")
    out = tmp_path / "out.zip"
    monkeypatch.setattr(mw.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (str(out), ""))
    win = mw.ModernMainWindow(settings=config.Settings())
    win.export_logs()
    produced = sorted(tmp_path.glob("out_*.zip"))
    assert len(produced) == 1
    with zipfile.ZipFile(produced[0]) as z:
        assert z.namelist() == [debug_log.debug_log_path().name]
        assert "导出前的一条记录" in z.read(z.namelist()[0]).decode("utf-8")
    win.close()


# ---------------------------------------------------------------- 瞬时错误分类

@pytest.mark.parametrize("message", [
    "网络/服务暂时不可用（超时、429 或 5xx）。这不是登录失效，无需重新登录或复制任何凭证；保留上次快照稍后重试。",
    "同步失败：请求超时",
    "HTTP 429 Too Many Requests",
    "HTTP 503 服务不可用",
    "网络或服务异常（保留登录状态）",
    "页面返回空内容（可能是结构变化或临时异常），不是登录失效；保留上次快照稍后重试。",
    "Connection timed out",
])
def test_transient_errors_are_recognized(message):
    assert app_mod.is_transient_sync_error(message) is True


@pytest.mark.parametrize("message", [
    "未登录或会话已过期",
    "识别为登录页 / 公开「关于」页：请先在浏览器中登录",
    "未登录或会话不可用：Cookie 已失效",
])
def test_signed_out_errors_are_not_transient(message):
    assert app_mod.is_transient_sync_error(message) is False


# ---------------------------------------------------------------- 休眠 / 唤醒

def _controller_stub():
    ctl = SimpleNamespace()
    ctl._syncing = True
    ctl._sync_enrich_current = False
    ctl._after_sync = {"open"}
    ctl._last_sync_ok = True
    ctl._log = lambda *a, **k: None
    ctl.set_login_status = lambda *a, **k: None
    ctl._toast = lambda *a, **k: None
    ctl.window = SimpleNamespace(set_busy=lambda *a, **k: None,
                                 update_running_state=lambda: None)
    return ctl


def test_transient_sync_failure_is_quiet_and_retries(monkeypatch):
    ctl = _controller_stub()
    toasts, statuses, logs, busy, retries = [], [], [], [], []
    ctl._toast = lambda *a, **k: toasts.append((a, k))
    ctl.set_login_status = lambda *a, **k: statuses.append(a)
    ctl._log = lambda *a, **k: logs.append(a)
    ctl.window.set_busy = lambda *a, **k: busy.append(a)
    ctl._schedule_sync_retry = lambda: retries.append(True)
    msg = "网络/服务暂时不可用（超时、429 或 5xx），保留上次快照稍后重试"

    app_mod.Application._on_sync_fail(ctl, msg)
    assert ctl._syncing is False
    assert ctl._last_sync_ok is False and ctl._after_sync == set()
    assert toasts == [] and statuses == [] and logs == [], \
        "瞬时错误不弹通知、不改登录状态、不重复写 INFO 流水"
    assert busy == [(False, "")], "状态行不放失败提示"
    assert retries == [True]
    text = debug_log.debug_log_path().read_text("utf-8")
    assert "[WARN]" in text and "同步暂时不可用" in text
    assert "[ERROR]" not in text, "瞬时错误不写 ERROR 堆栈"


def test_signed_out_failure_still_notifies():
    ctl = _controller_stub()
    toasts, statuses = [], []
    ctl._toast = lambda *a, **k: toasts.append((a, k))
    ctl.set_login_status = lambda text, ok=None: statuses.append(text)
    app_mod.Application._on_sync_fail(ctl, "未登录或会话已过期")
    assert toasts and toasts[0][1]["severe"] is True
    assert statuses and "未登录" in statuses[0]


def test_retry_backoff_is_bounded(monkeypatch):
    scheduled = []
    monkeypatch.setattr(app_mod.QTimer, "singleShot",
                        staticmethod(lambda ms, fn: scheduled.append(ms)))
    ctl = SimpleNamespace(_sync_retry=0, _next_sync=None,
                          sync_now=lambda auto=False: None)
    for _ in range(4):
        app_mod.Application._schedule_sync_retry(ctl)
    assert scheduled == [d * 1000 for d in app_mod.SYNC_RETRY_DELAYS_SEC]
    assert ctl._sync_retry == len(app_mod.SYNC_RETRY_DELAYS_SEC)
    assert ctl._next_sync is not None


def test_auto_sync_skips_during_wake_grace(qapp, monkeypatch):
    created = []

    class FakeWorker:
        def __init__(self, *a, **k):
            created.append(True)
            self.progress = self.succeeded = self.failed = self.finished = \
                SimpleNamespace(connect=lambda fn: None)

        def start(self): pass

        def deleteLater(self): pass

    monkeypatch.setattr(app_mod, "SyncWorker", FakeWorker)
    ctl = app_mod.Application([])
    ctl.window = SimpleNamespace(set_busy=lambda *a, **k: None)
    ctl._wake_grace_until = datetime.now() + timedelta(seconds=60)
    ctl.sync_now(auto=True)
    assert created == [], "宽限期内不发起自动同步"
    ctl._sleep_day = date.today().isoformat()
    ctl.sync_now(auto=True)
    assert created == [], "低内存休眠期间也不发起自动同步"
    ctl._sleep_day = ""
    ctl._wake_grace_until = None
    ctl.sync_now(auto=True)
    assert created == [True]


def test_wake_delays_sync_instead_of_500ms(qapp, monkeypatch):
    scheduled = []
    monkeypatch.setattr(app_mod.QTimer, "singleShot",
                        staticmethod(lambda ms, fn: scheduled.append(ms)))
    ctl = app_mod.Application([])
    ctl._sleep_day = date.today().isoformat()
    monkeypatch.setattr(ctl, "save_settings", lambda d: True)
    monkeypatch.setattr(ctl, "_ensure_window", lambda: None)
    monkeypatch.setattr(ctl, "_build_tray", lambda: None)
    monkeypatch.setattr(ctl, "_migrate_labels", lambda: None)
    monkeypatch.setattr(ctl, "_prune_zero_tasks", lambda: None)
    monkeypatch.setattr(ctl, "_log", lambda m: None)
    ctl.window = SimpleNamespace(refresh_all=lambda: None, show=lambda: None)
    ctl.tray = SimpleNamespace(show=lambda: None)
    ctl.app = None
    ctl._wake_from_sleep(show=False)
    assert ctl._wake_grace_until is not None
    assert ctl._wake_grace_until - datetime.now() > timedelta(seconds=30)
    assert scheduled == [app_mod.WAKE_NETWORK_GRACE_SEC * 1000]
    assert 500 not in scheduled
    assert ctl._sync_retry == 0
