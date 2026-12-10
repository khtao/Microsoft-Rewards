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

def test_debug_log_rotates_and_never_grows_unbounded(tmp_path, monkeypatch):
    from rewards_assistant.core import config, debug_log

    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    config.clear_path_cache()
    debug_log._log_path_for.cache_clear()
    debug_log._ENABLED = None

    chunk = "长期运行压力测试" * 300          # 一条约 2 KiB
    for i in range(2200):                  # 超过 4 轮 2 MiB 轮转
        debug_log.info("longrun", chunk, seq=i)

    path = debug_log.debug_log_path()
    assert path.stat().st_size <= debug_log.MAX_LOG_BYTES
    backups = sorted(path.parent.glob("debug.log.*"))
    assert len(backups) == debug_log.MAX_LOG_BACKUPS
    raw = debug_log.read_recent_text()
    assert len(raw.encode("utf-8")) <= debug_log.MAX_LOG_READ_BYTES
    assert "长期运行压力测试" in raw
    debug_log._ENABLED = None


def test_housekeeping_prunes_only_generated_files(tmp_path, monkeypatch):
    from rewards_assistant.core import config, debug_log, housekeeping

    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    config.clear_path_cache()
    debug_log._log_path_for.cache_clear()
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
    assert "debug_log.read_recent_text()" in win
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
