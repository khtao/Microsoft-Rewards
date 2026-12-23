# -*- coding: utf-8 -*-
"""长期运行资源上限与 Release 命名回归。

只测实质性代码行为：日志轮转、每日清理、导出有界读取、打包脚本的版本
与处理器要求声明。演示图与 README 属于交付素材，不设测试用例。
全部离线，日志轮转与清理都在临时数据目录里做，不碰用户真实数据。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


# ---------------------------------------------------------------- 日志与文件上限

def test_weekly_log_never_grows_unbounded_and_prunes_by_week(tmp_path, monkeypatch):
    """一周一份、无字节轮转备份；超过一年的按整周删除。"""
    from datetime import date, timedelta

    from rewards_assistant.core import config, debug_log

    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    config.clear_path_cache()
    debug_log._path_for.cache_clear()
    debug_log._ENABLED = None

    chunk = "长期运行压力测试" * 300          # 一条约 2 KiB
    for i in range(2200):
        debug_log.info("longrun", chunk, seq=i)

    path = debug_log.debug_log_path()
    assert config.WEEK_LOG_RE.match(path.name)
    assert path.name == config.week_log_name()
    assert not list(path.parent.glob("debug.log.*")), "不再按字节轮转出备份"
    assert len(list(path.parent.glob("*.log"))) == 1
    raw = debug_log.read_recent_text()
    assert len(raw.encode("utf-8")) <= debug_log.MAX_LOG_READ_BYTES
    assert "长期运行压力测试" in raw

    # 造出一年前的周文件（按真实周起止日期命名）与一份近期的
    cutoff = date.today() - timedelta(days=config.LOG_RETENTION_DAYS)
    old_monday = cutoff - timedelta(days=cutoff.weekday() + 14)
    for offset in (0, 7):
        a = old_monday + timedelta(days=offset)
        b = a + timedelta(days=6)
        (path.parent / f"{a.isoformat()}_{b.isoformat()}.log").write_text(
            "old", encoding="utf-8")
    near_monday = date.today() - timedelta(days=date.today().weekday() + 7)
    near = path.parent / (f"{near_monday.isoformat()}_"
                          f"{(near_monday + timedelta(days=6)).isoformat()}.log")
    near.write_text("recent", encoding="utf-8")

    removed = debug_log.prune_log_files()
    assert removed == 2
    assert near.exists(), "一年内的周日志保留"
    assert path.exists(), "当前周日志绝不删除"
    assert len(list(path.parent.glob("*.log"))) == 2
    debug_log._ENABLED = None


def test_housekeeping_prunes_only_generated_files(tmp_path, monkeypatch):
    from rewards_assistant.core import config, debug_log, housekeeping

    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    config.clear_path_cache()
    debug_log._path_for.cache_clear()
    d = config.data_dir()
    d.mkdir(parents=True, exist_ok=True)

    for i in range(9):
        p = d / f"run-log-2026120{i}.zip"
        p.write_bytes(b"z" * 64)
        stamp = time.time() + i
        os.utime(p, (stamp, stamp))
    for i in range(6):
        q = d / f"automation_edge_profile_{i}"
        q.mkdir()
        stamp = time.time() + i
        os.utime(q, (stamp, stamp))
    stale = d / "debug.log.99"
    stale.write_text("old", encoding="utf-8")
    (d / "rewards.db").write_text("KEEP", encoding="utf-8")
    (d / "settings.json").write_text("KEEP", encoding="utf-8")

    out = housekeeping.prune_generated_files()
    assert set(out) == {"logs", "exports", "profiles"}
    assert len(list(d.glob("run-log-*.zip"))) == housekeeping.MAX_EXPORT_ZIPS
    assert len(list(d.glob("automation_edge_profile_*"))) == housekeeping.MAX_PROFILE_DIRS
    assert not stale.exists()
    assert (d / "rewards.db").read_text("utf-8") == "KEEP"
    assert (d / "settings.json").read_text("utf-8") == "KEEP"


def test_app_runs_daily_housekeeping_and_bounded_log_export():
    app = _src("rewards_assistant/runtime/app.py")
    win = _src("rewards_assistant/ui/main_window.py")
    assert "daily_housekeeping()" in app
    assert "_housekeeping_timer" in app
    assert "QPixmapCache.clear()" in app and "gc.collect()" in app
    # 导出 zip 里只有一份周日志：没有 run.log / search_actions.jsonl / README
    assert 'z.write(dbg, arcname=dbg.name)' in win
    assert "run_log_view" not in win and "action_log_view" not in win
    export_body = win.split("def export_logs", 1)[1].split("def capture_html", 1)[0]
    assert '"README.txt"' not in export_body
    assert "导出时间" not in export_body
    assert '"run.log"' not in win
    assert "dbg.read_text" not in win


# ---------------------------------------------------------------- Release 命名

def test_release_files_carry_version_and_processor_requirement():
    deb, mac = _src("build_deb.sh"), _src("build_macos.sh")
    bat, iss = _src("installer/build_inno.bat"), _src("installer/setup.iss")
    yml = _src(".github/workflows/build.yml")

    assert "X-Processor-Requirement: $CPU_BASELINE" in deb
    assert "x86-64-v2" in deb and "ARMv8-A" in deb
    assert "CPU_BASELINE" in mac and "Apple Silicon" in mac
    assert "_%VER%_%ARCH%_Setup" in bat
    assert "ArchitecturesAllowed={#MyArchAllowed}" in iss
    assert "OutputBaseFilename={#MyOutputBaseFilename}" in iss
    assert "release name must carry version + CPU arch" in yml
    assert "MSRewardsAssistant_*_Setup.exe" in yml
