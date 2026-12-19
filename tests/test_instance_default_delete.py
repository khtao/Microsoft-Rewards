# -*- coding: utf-8 -*-
"""全独立账号布局：无「默认账号」偏好、所有账号可删、浏览器启动链路契约。

2.6 起所有账号地位相同：``default`` 只是首个账号的 id，``instance.json``
里不再有 ``is_default`` 标记，也没有 ``default_instance.json`` 共享指针、
「设为默认」按钮或「默认」状态标签；旧标记在升级迁移时清掉。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from rewards_assistant.core import autostart, config, instances
from rewards_assistant.automation import browser
from rewards_assistant.ui import viewmodel as vm

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    instances.ensure_current_meta()
    yield


def _make(monkeypatch=None, label="工作账号", ident=None):
    entry = instances.create_instance(label, "zh")
    if ident is not None:
        assert entry["id"] == ident, entry["id"]
    return entry


def _meta(ident: str) -> dict:
    return json.loads((config.instance_home(ident) / config.INSTANCE_META)
                      .read_text("utf-8"))


# ---------------------------------------------------------------- 无默认偏好

def test_default_preference_api_is_gone():
    """2.6 起不再暴露任何「设为默认 / 启动默认账号」的读写接口。"""
    for name in ("preferred_default_id", "set_preferred_default",
                 "is_preferred_default", "DEFAULT_META_FLAG",
                 "_preferred_default_for"):
        assert not hasattr(config, name), name
    assert not hasattr(instances, "set_default_instance")
    root = config.base_data_dir()
    assert not (root / "default_instance.json").exists()
    assert not (root / "instances").exists()
    assert all(p.is_dir() for p in root.iterdir())
    assert _meta("default")["id"] == "default"
    assert "is_default" not in _meta("default")


def test_entries_expose_no_default_preference_fields():
    _make(None, "工作账号", "acct-2")
    for e in instances.list_instances():
        assert "is_preferred_default" not in e
        assert "can_set_default" not in e
        assert e["can_delete"] == bool(e["current"])
    from rewards_assistant.runtime import bootstrap
    for a in bootstrap.read_accounts():
        assert "is_default" not in a


def test_instance_id_falls_back_to_first_account_without_preference(monkeypatch):
    """不带 --instance 时回落到 default，只是首个账号的 id，不是偏好。"""
    _make(monkeypatch, "工作账号", "acct-2")
    monkeypatch.delenv(config.ENV_INSTANCE, raising=False)
    assert config.instance_id() == config.DEFAULT_INSTANCE == "default"
    monkeypatch.setenv(config.ENV_INSTANCE, "acct-2")
    assert config.instance_id() == "acct-2", "显式 --instance 优先"
    assert config.data_dir() == config.instance_home("acct-2")


def test_migration_drops_legacy_default_flag_and_pointer():
    from rewards_assistant.runtime import bootstrap
    root = config.base_data_dir()
    _make(None, "工作账号", "acct-2")
    meta_path = root / "acct-2" / config.INSTANCE_META
    obj = _meta("acct-2")
    obj["is_default"] = True
    obj["auto_login"] = True
    meta_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    (root / "default_instance.json").write_text(
        '{"id": "acct-2"}', encoding="utf-8")
    assert bootstrap.migrate_layout() in ("migrated", "already")
    assert not (root / "default_instance.json").exists()
    assert "is_default" not in _meta("acct-2")
    assert _meta("acct-2")["auto_login"] is True, "其它标记原样保留"
    assert bootstrap.read_accounts()[0]["id"] == "default"
    # 只有 auto_login 能改变启动目标，旧指针 / 旧标记都不参与决策
    assert bootstrap.plan(None, running=False)["spawn"] == ["acct-2"]
    obj = _meta("acct-2")
    obj.pop("auto_login")
    meta_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    assert bootstrap.plan(None, running=False)["spawn"] == ["default"]


# ---------------------------------------------------------------- 删除

def test_delete_allows_non_current_account(monkeypatch):
    """账户页能删除任意账号；只有当前账号删除才需要关窗口。"""
    made = _make(monkeypatch, "工作账号", "acct-2")
    home = config.instance_home(str(made["id"]))
    out = instances.delete_instance(str(made["id"]))
    assert out["deleted"] is True and out["is_current"] is False
    assert not home.exists()
    assert (config.base_data_dir() / "default").is_dir()


def test_delete_allows_first_account(monkeypatch):
    """首个账号同样是普通账号，删除只清它自己的目录。"""
    _make(monkeypatch, "工作账号", "acct-2")
    home = config.instance_home("default")
    (home / "marker.txt").write_text("default-data", encoding="utf-8")
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    out = instances.delete_instance("default")
    assert out["deleted"] is True and out["id"] == "default"
    assert not home.exists()
    assert (config.base_data_dir() / "acct-2").is_dir()
    assert not (config.base_data_dir() / "default_instance.json").exists()
    assert [e["id"] for e in instances.list_instances()] == ["acct-2"]


def test_delete_current_removes_only_its_own_directory(monkeypatch):
    _make(monkeypatch, "工作账号", "acct-2")
    _make(monkeypatch, "私人账号", "acct-3")
    root = config.base_data_dir()
    acct2, acct3 = root / "acct-2", root / "acct-3"
    (acct2 / "marker.txt").write_text("a", encoding="utf-8")
    (acct3 / "marker.txt").write_text("b", encoding="utf-8")

    monkeypatch.setenv(config.ENV_INSTANCE, "acct-2")
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    out = instances.delete_instance("acct-2")
    assert out["deleted"] is True and out["id"] == "acct-2"
    assert not acct2.exists()
    assert acct3.exists() and (acct3 / "marker.txt").exists()
    assert (root / "default").is_dir()
    assert "acct-2" not in [e["id"] for e in instances.list_instances()]
    # 没有需要转移的「默认」标记
    for ident in ("default", "acct-3"):
        assert "is_default" not in _meta(ident)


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


# ---------------------------------------------------------------- 界面与文案契约

def test_settings_page_has_no_set_default_entry():
    win = (ROOT / "rewards_assistant" / "ui" / "main_window.py").read_text("utf-8")
    assert win.count('Card(number="') == 7
    assert "QInputDialog" not in win
    assert "QFontMetrics" in win
    for gone in ("can_set_default", "is_preferred_default", "instance_set_default",
                 "app.set_default_instance", "def set_default_instance"):
        assert gone not in win, gone
    start = win.index("    def refresh_instances(")
    end = win.index("    def current_search_rounds(", start)
    body = win[start:end]
    for needle in ('entry["can_delete"]', 'tr(lang, "instance_delete")',
                   'tr(lang, "instance_open")', 'tr(lang, "instance_current")',
                   "app.delete_instance(i)"):
        assert needle in body, needle
    assert body.index("row.addWidget(label, 1)") < body.index(
        'tr(lang, "instance_delete")')


def test_no_default_account_copy_in_i18n():
    for lang in ("zh", "en"):
        for key in ("instance_default", "instance_preferred",
                    "instance_set_default", "instance_set_default_done"):
            assert vm.tr(lang, key) == key, (lang, key)
    for key in ("instance_current", "instance_open", "instance_delete",
                "account_settings"):
        assert vm.tr("zh", key) != key and vm.tr("en", key) != key
    assert vm.tr("zh", "calendar") == "积分日历"
    assert vm.tr("zh", "default_summary") == "拟人搜索"
    assert vm.tr("en", "calendar") == "Points calendar"
    assert vm.tr("en", "default_summary") == "Human-like search"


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
