# -*- coding: utf-8 -*-
"""性能与清理回归：热路径不回退、无重复/无效代码、版本单一真源。

不测绝对耗时（CI 磁盘抖动大），只锁住**结构性优化**是否还在：
路径缓存、单条日志只 mkdir 一次、kv 表就绪标记、短连接只算一次路径。
"""
from __future__ import annotations

import ast
import os
import sqlite3
from pathlib import Path

import pytest

from rewards_assistant.core import config, state

ROOT = Path(__file__).resolve().parents[1]


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


# ---------------------------------------------------------------- 1. 无效代码

def test_no_duplicate_top_level_definitions():
    """engines.py 曾把 on_engine_domain / _first_visible 各定义两次，
    第一份被静默覆盖，是纯死代码。"""
    for rel in ("rewards_assistant/automation/engines.py",):
        tree = ast.parse(_src(rel))
        names = [n.name for n in tree.body
                 if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
        assert len(names) == len(set(names)), f"{rel} 仍有重复定义: {names}"


def test_no_unused_qt_import_in_login_guide():
    src = _src("rewards_assistant/ui/login_guide.py")
    assert "from PySide6.QtWidgets import QApplication" not in src
    assert "QWidget" in src


def test_log_buffer_is_bounded_deque():
    src = _src("rewards_assistant/ui/main_window.py")
    assert "from collections import deque" in src
    assert "deque(maxlen=500)" in src
    assert "self._log_lines[-500:]" not in src, "每条日志整表拷贝已回退"


# ---------------------------------------------------------------- 2. 重复逻辑收拢

def test_unlink_quiet_is_the_single_delete_helper():
    from rewards_assistant.core import credentials, sync_state
    for mod in (config, credentials, sync_state, state):
        src = Path(mod.__file__).read_text("utf-8")
        # 只允许 state 自己实现 unlink_quiet；其它模块不得再手写
        # 「try + unlink(missing_ok=True) + except OSError: pass」的成对块
        if "def unlink_quiet" in src:
            continue
        assert "unlink_quiet(" in src, f"{mod.__name__} 未复用统一删除 helper"
    assert callable(state.unlink_quiet)


def test_unlink_quiet_handles_missing_and_none(tmp_path):
    p = tmp_path / "a.tmp"
    p.write_text("x", "utf-8")
    state.unlink_quiet(p, None, tmp_path / "missing", p)
    assert not p.exists()


def test_credentials_data_dir_delegates_to_config(tmp_path, monkeypatch):
    """路径规则只在 config 定义一次，credentials 不再自己派生一遍。"""
    from rewards_assistant.core import credentials
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    assert credentials.data_dir() == config.data_dir()


# ---------------------------------------------------------------- 3. 存储热路径

def test_path_cache_switches_with_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "a"))
    a = config.data_dir()
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "b"))
    b = config.data_dir()
    assert a != b and b == tmp_path / "b" / "default"
    # 显式实例切换也不能命中旧缓存
    monkeypatch.setenv(config.ENV_INSTANCE, "acct-2")
    assert config.data_dir() == tmp_path / "b" / "acct-2"


def test_path_cache_can_be_cleared(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "c"))
    p = config.data_dir()
    p.rmdir()                          # 模拟目录被外部删掉
    config.clear_path_cache()
    assert config.data_dir().is_dir()


def test_session_computes_db_path_only_once():
    src = _src("rewards_assistant/core/state.py")
    assert "yield conn, path" in src
    assert "def _create_schema(conn: sqlite3.Connection, path: Path)" in src
    assert "def _connect(path: Path)" in src
    # _create_schema 内部不得再自己调 db_file()
    body = src.split("def _create_schema", 1)[1].split("\ndef ", 1)[0]
    assert "db_file()" not in body


def test_journal_mode_pragma_is_set_only_at_startup():
    src = _src("rewards_assistant/core/state.py")
    assert src.count("PRAGMA journal_mode=DELETE") == 1
    assert "ensure()" in src.split("PRAGMA journal_mode=DELETE", 1)[0][-400:]


def test_kv_ready_skips_repeated_schema_check(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    key = str(state.db_file())
    state._kv_ready.discard(key)
    assert state.ensure() == "ok"
    assert key in state._kv_ready
    # 之后再读写不会清掉标记（说明没重跑 sqlite_master 查询）
    state.kv_set("probe", b"1")
    state.kv_get("probe")
    assert key in state._kv_ready


def test_corrupt_rebuild_clears_kv_ready(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    state.ensure()
    key = str(state.db_file())
    assert key in state._kv_ready
    state.db_file().write_bytes(b"BROKEN" * 64)
    assert state.ensure() == "rebuilt"
    with sqlite3.connect(str(state.db_file())) as conn:
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='kv'"
        ).fetchone(), "重建后 kv 表必须真的存在"


# ---------------------------------------------------------------- 4. 日志热路径

def test_debug_log_caches_dir_and_redactor():
    src = _src("rewards_assistant/core/debug_log.py")
    assert "_dir_ready" in src and "_redact_fn" in src
    assert "@lru_cache(maxsize=16)" in src
    body = src.split("def _append", 1)[1].split("\ndef ", 1)[0]
    assert "mkdir(parents=True, exist_ok=True)" in body
    assert body.count("mkdir") == 1, "只允许在缓存未命中时 mkdir"


def test_single_log_file_still_holds_after_optimization(tmp_path, monkeypatch):
    from rewards_assistant.core import debug_log
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path))
    debug_log._ENABLED = None
    debug_log.info("perf", "只写一次")
    text = debug_log.debug_log_path().read_text("utf-8")
    assert text.count("只写一次") == 1
    assert config.log_path() == config.search_log_path() == debug_log.debug_log_path()
    debug_log._ENABLED = None


# ---------------------------------------------------------------- 5. 版本

def test_version_is_2_4():
    assert config.APP_VERSION == "2.4"
    assert _src("MSRewardsAssistant.spec").count("APP_VERSION = '2.4'") == 1
    assert '#define MyAppVersion "2.4"' in _src("installer/setup.iss")
    assert "$VersionExpected = '2.4'" in _src("installer/verify_setup.ps1")


def test_no_stale_version_literals():
    import re
    stale = re.compile(r"(?<![0-9A-Za-z_.])2\.[0123](?![0-9A-Za-z_.])")
    for rel in ("README.md", "docs/ARCHITECTURE.md", "installer/README.md",
                "installer/verify_clean_vm.md", "installer/setup.iss",
                "installer/verify_setup.ps1", "MSRewardsAssistant.spec",
                "build_macos.sh"):
        assert not stale.search(_src(rel)), rel
    # 图标坐标与动画帧时长是数值，不是版本号，必须保留
    assert "px(2.2)" in _src("rewards_assistant/ui/icons.py")
    assert "FRAME_SECONDS = 2.2" in _src("rewards_assistant/ui/login_guide.py")
