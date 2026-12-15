# -*- coding: utf-8 -*-
"""全独立账号布局：默认标记、默认账号可删、浏览器启动链路契约。

数据根目录下**直接**是若干账号目录，没有 ``instances/`` 中间层，也没有
``default_instance.json`` 共享指针——「启动默认账号」的标记写在各账号自己
的 ``instance.json`` 里。默认账号与其它账号地位相同，同样可以整体删除。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from rewards_assistant.core import autostart, config, instances; from rewards_assistant.automation import browser
from rewards_assistant.ui import viewmodel as vm

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    instances.ensure_current_meta()
    yield
    config._preferred_default_for.cache_clear()


def _make(monkeypatch=None, label="工作账号", ident=None):
    entry = instances.create_instance(label, "zh")
    if ident is not None:
        assert entry["id"] == ident, entry["id"]
    return entry


def _meta(ident: str) -> dict:
    return json.loads((config.instance_home(ident) / config.INSTANCE_META)
                      .read_text("utf-8"))


# ---------------------------------------------------------------- 默认标记

def test_default_flag_lives_in_account_meta_not_root():
    assert config.preferred_default_id() == config.DEFAULT_INSTANCE
    root = config.base_data_dir()
    assert not (root / "default_instance.json").exists()
    assert not (root / "instances").exists()
    # 根目录下只有账号目录本身
    assert all(p.is_dir() for p in root.iterdir())
    assert _meta("default")["id"] == "default"


def test_set_default_writes_is_default_into_that_account_only():
    _make(None, "工作账号", "acct-2")
    assert instances.set_default_instance("acct-2")["id"] == "acct-2"
    assert config.preferred_default_id() == "acct-2"
    assert _meta("acct-2").get(config.DEFAULT_META_FLAG) is True
    assert config.DEFAULT_META_FLAG not in _meta("default")
    assert not (config.base_data_dir() / "default_instance.json").exists()

    entries = instances.list_instances()
    assert entries[0]["id"] == "acct-2", "启动默认账号排第一"
    acct = next(e for e in entries if e["id"] == "acct-2")
    builtin = next(e for e in entries if e["id"] == "default")
    assert acct["is_preferred_default"] is True and acct["can_set_default"] is False
    assert builtin["is_builtin_default"] is True
    assert builtin["can_set_default"] is True
    assert builtin["can_delete"] is True


def test_legacy_pointer_file_is_ignored_and_removed_by_migration():
    from rewards_assistant.runtime import bootstrap
    root = config.base_data_dir()
    (root / "default_instance.json").write_text(
        '{"id": "ghost"}', encoding="utf-8")
    config._preferred_default_for.cache_clear()
    assert config.preferred_default_id() == "default"
    assert bootstrap.migrate_layout() in ("already", "migrated", "none")
    assert not (root / "default_instance.json").exists()
    with pytest.raises(ValueError):
        config.set_preferred_default("ghost")


def test_pointer_only_applies_without_explicit_instance(monkeypatch):
    _make(monkeypatch, "工作账号", "acct-2")
    config.set_preferred_default("acct-2")
    monkeypatch.delenv(config.ENV_INSTANCE, raising=False)
    assert config.instance_id() == "acct-2"
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    assert config.instance_id() == "default", "显式 --instance 优先于默认标记"


def test_set_default_does_not_move_current_process(monkeypatch):
    _make(monkeypatch, "工作账号", "acct-2")
    before = (config.data_dir(), config.single_instance_key())
    instances.set_default_instance("acct-2")
    assert (config.data_dir(), config.single_instance_key()) == before
    assert config.instance_id() == "default"


# ---------------------------------------------------------------- 删除

def test_delete_allows_non_current_account(monkeypatch):
    """账户页能删除任意账号；只有当前账号删除才需要关窗口。"""
    made = _make(monkeypatch, "工作账号", "acct-2")
    home = config.instance_home(str(made["id"]))
    out = instances.delete_instance(str(made["id"]))
    assert out["deleted"] is True and out["is_current"] is False
    assert not home.exists()
    assert (config.base_data_dir() / "default").is_dir()


def test_delete_allows_builtin_default(monkeypatch):
    """默认账号不再是「不可删的根目录」，删除只清它自己的目录。"""
    _make(monkeypatch, "工作账号", "acct-2")
    home = config.instance_home("default")
    (home / "marker.txt").write_text("default-data", encoding="utf-8")
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    out = instances.delete_instance("default")
    assert out["deleted"] is True and out["id"] == "default"
    assert not home.exists()
    assert (config.base_data_dir() / "acct-2").is_dir()
    assert not (config.base_data_dir() / "default_instance.json").exists()
    assert config.preferred_default_id() != "default"


def test_delete_allows_preferred_default_and_repoints(monkeypatch):
    _make(monkeypatch, "工作账号", "acct-2")
    _make(monkeypatch, "私人账号", "acct-3")
    instances.set_default_instance("acct-2")
    monkeypatch.setenv(config.ENV_INSTANCE, "acct-2")
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    assert instances.delete_instance("acct-2")["deleted"] is True
    assert config.preferred_default_id() in {"default", "acct-3"}
    assert config.preferred_default_id() != "acct-2"
    assert config.DEFAULT_META_FLAG in _meta(config.preferred_default_id()) \
        or config.preferred_default_id() == "default"


def test_delete_current_removes_only_its_own_directory(monkeypatch):
    _make(monkeypatch, "工作账号", "acct-2")
    _make(monkeypatch, "私人账号", "acct-3")
    root = config.base_data_dir()
    acct2, acct3 = root / "acct-2", root / "acct-3"
    (acct2 / "marker.txt").write_text("a", encoding="utf-8")
    (acct3 / "marker.txt").write_text("b", encoding="utf-8")
    instances.set_default_instance("acct-3")

    monkeypatch.setenv(config.ENV_INSTANCE, "acct-2")
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    out = instances.delete_instance("acct-2")
    assert out["deleted"] is True and out["id"] == "acct-2"
    assert not acct2.exists()
    assert acct3.exists() and (acct3 / "marker.txt").exists()
    assert (root / "default").is_dir(), "默认账号目录不受影响"
    assert config.preferred_default_id() == "acct-3"
    assert "acct-2" not in [e["id"] for e in instances.list_instances()]


def test_deleting_last_account_leaves_no_shared_files(monkeypatch):
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    instances.delete_instance("default")
    root = config.base_data_dir()
    assert not (root / "default_instance.json").exists()
    assert not (root / "instances").exists()
    assert not any(p.is_file() for p in root.iterdir()), \
        "根目录不该残留任何共享状态文件"
    assert instances.list_instances() == []


def test_delete_clears_autostart_when_enabled(monkeypatch):
    _make(monkeypatch, "工作账号", "acct-2")
    monkeypatch.setenv(config.ENV_INSTANCE, "acct-2")
    calls = []
    monkeypatch.setattr(autostart, "is_enabled", lambda: True)
    monkeypatch.setattr(autostart, "set_enabled",
                        lambda v: calls.append(v) or True)
    instances.delete_instance("acct-2")
    assert calls == [False]


# ---------------------------------------------------------------- 统一浏览器入口

def _launch_fixtures(monkeypatch, tmp_path, cookies):
    snap = tmp_path / "profile"
    ctx = SimpleNamespace(pages=[], close=lambda: None)
    injected = []
    monkeypatch.setattr(browser, "playwright_cookies", lambda store=None: cookies)
    monkeypatch.setattr(browser, "new_automation_profile_dir",
                        lambda *a, **k: snap)
    monkeypatch.setattr(browser, "launch_edge", lambda *a, **k: ctx)
    monkeypatch.setattr(browser, "inject_saved_cookies",
                        lambda *a, **k: injected.append(1) or len(cookies))
    monkeypatch.setattr(browser, "cleanup_automation_profile",
                        lambda *a, **k: None)
    return snap, ctx, injected


def test_launch_automation_edge_requires_credentials_by_default(monkeypatch, tmp_path):
    _launch_fixtures(monkeypatch, tmp_path, [])
    with pytest.raises(RuntimeError, match="尚未保存登录会话"):
        browser.launch_automation_edge(object(), headless=False)


# ---------------------------------------------------------------- 界面契约

def test_settings_page_puts_delete_next_to_the_name():
    win = (ROOT / "rewards_assistant" / "ui" / "main_window.py").read_text("utf-8")
    assert win.count('Card(number="') == 7
    assert "QInputDialog" not in win
    assert "QFontMetrics" in win
    for needle in ("entry[\"can_delete\"]", "entry[\"can_set_default\"]",
                   "entry[\"is_preferred_default\"]",
                   "tr(lang, \"instance_delete\")",
                   "tr(lang, \"instance_set_default\")",
                   "app.delete_instance(i)", "app.set_default_instance(i)"):
        assert needle in win, needle
    start = win.index("    def refresh_instances(")
    end = win.index("    def current_search_rounds(", start)
    body = win[start:end]
    assert body.index("row.addWidget(label, 1)") < body.index(
        'tr(lang, "instance_delete")')
    assert "instance_open" in body and "instance_preferred" in body
    assert "is_builtin_default" not in body


def test_delete_instance_has_two_confirmations_and_exits():
    win = (ROOT / "rewards_assistant" / "ui" / "main_window.py").read_text("utf-8")
    start = win.index("    def delete_instance(self, ident: str")
    end = win.index("    # ------------------------------------------------------------ 日志 / 抓取",
                    start)
    method = win[start:end]
    assert method.count("QMessageBox.question(") == 2
    assert method.count("QMessageBox.StandardButton.No") >= 2
    assert "instances.delete_instance(ident)" in method
    assert "self.store.close_thread_connection()" in method
    assert "self.controller.quit" in method
    assert "self.settings_page.refresh_instances()" in method
    assert "confirmed: bool = False" in method
    assert "QMessageBox.StandardButton.Yes" in method


def test_entrypoint_uses_launcher_and_pins_instance_before_data_layer():
    src = (ROOT / "rewards_assistant" / "__main__.py").read_text("utf-8")
    assert "bootstrap.plan(None)" in src and "bootstrap.migrate_layout()" in src
    assert "set_instance_id(instance)" in src
    assert "GATE_ENV" not in src and "if picker:" not in src
    assert "XDG_CACHE_HOME" in src
    assert "if instance is None:" in src
    assert "for ident in outcome.get(\"spawn\", [])" in src


def test_i18n_covers_instance_actions():
    keys = ("account_delete_short", "instance_preferred", "instance_set_default", "instance_delete",
            "instance_set_default_done", "instance_delete_title",
            "instance_delete_q1", "instance_delete_q2", "instance_deleted",
            "instance_busy", "account_settings")
    for key in keys:
        assert vm.tr("zh", key) and vm.tr("zh", key) != key
        assert vm.tr("en", key) and vm.tr("en", key) != key


def test_automation_launcher_cleans_up_on_launch_failure(monkeypatch, tmp_path):
    snap = tmp_path / "profile"
    cleaned = []
    monkeypatch.setattr(browser, "playwright_cookies",
                        lambda store=None: [{"name": "a", "value": "b"}])
    monkeypatch.setattr(browser, "new_automation_profile_dir",
                        lambda *a, **k: snap)
    monkeypatch.setattr(browser, "cleanup_automation_profile",
                        lambda *a, **k: cleaned.append((a, k)))

    def boom(*a, **k):
        raise RuntimeError("edge missing")

    monkeypatch.setattr(browser, "launch_edge", boom)
    with pytest.raises(RuntimeError, match="edge missing"):
        browser.launch_automation_edge(object(), headless=False)
    assert len(cleaned) == 1 and cleaned[0][0][0] == snap
