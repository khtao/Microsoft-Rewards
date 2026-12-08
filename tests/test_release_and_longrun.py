# -*- coding: utf-8 -*-
"""本轮交付契约：README 演示动图、长期运行资源上限、Release 版本+架构命名。

全部离线；日志轮转与清理都在临时数据目录里做，不碰用户真实数据。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


# ---------------------------------------------------------------- 演示动图

def test_overview_gif_is_a_looping_window_sized_scroll_demo():
    Image = pytest.importorskip("PIL.Image")
    from PIL import ImageChops, ImageStat

    path = ROOT / "assets" / "overview.gif"
    assert path.stat().st_size > 20_000
    assert path.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    with Image.open(path) as im:
        assert im.size == (392, 760), "必须是正常窗口尺寸，不是拉高的长截图"
        assert im.n_frames >= 40
        assert im.info.get("loop") == 0, "GIF 必须无限循环"

        def frame(i):
            im.seek(i)
            return im.convert("RGB")

        light, scrolled, dark = frame(0), frame(6), frame(34)
        # 纵向滚动：同一主题下不同帧内容明显不同
        assert sum(ImageStat.Stat(ImageChops.difference(light, scrolled)).mean) > 30
        # 亮色 / 深色合并在同一个 GIF 里：背景亮度差要大
        lpx, dpx = light.getpixel((3, 400)), dark.getpixel((3, 400))
        assert sum(lpx) > 600 and sum(dpx) < 200, (lpx, dpx)


def test_readme_gif_generator_matches_shipped_asset():
    script = _src("tools/render_readme_gif.py")
    assert "W, H = 392, 760" in script
    assert "SCROLL_STEPS" in script and "verticalScrollBar" in script
    assert 'set_pref("ui_theme", "深色")' in script
    assert 'set_pref("ui_theme", "浅色")' in script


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
