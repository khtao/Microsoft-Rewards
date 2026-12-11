# -*- coding: utf-8 -*-
"""按账户自动登录、开机直达主页、窗口按钮与最大化约束的行为回归。

全部只测实质性代码：meta 读写、启动器决策、自启命令、界面开关联动、
Qt 窗口 flags 与固定尺寸。不涉及 README / 演示素材。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

from rewards_assistant.core import autostart, config, instances  # noqa: E402
from rewards_assistant.runtime import bootstrap  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    instances.ensure_current_meta()
    yield
    config._preferred_default_for.cache_clear()


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


# ---------------------------------------------------------------- 按账户标记

def test_auto_login_is_per_account_and_persists():
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    assert instances.auto_login_enabled("default") is False
    assert instances.auto_login_enabled(ident) is False
    assert instances.set_auto_login(ident, True)["auto_login"] is True
    assert instances.auto_login_enabled("default") is False
    assert instances.auto_login_ids() == [ident]
    # 真落盘，不是只改了内存
    meta = json.loads(config.instance_meta_path(ident).read_text("utf-8"))
    assert meta["auto_login"] is True
    instances.set_auto_login(ident, False)
    assert instances.auto_login_ids() == []


def test_old_auto_login_mark_survives_migration(tmp_path):
    root = tmp_path / "data"
    (root / "acct-2").mkdir(parents=True)
    (root / "acct-2" / "instance.json").write_text(
        json.dumps({"id": "acct-2", "label": "工作账号",
                    "auto_login": True}), encoding="utf-8")
    assert bootstrap.migrate_layout() in ("migrated", "already")
    assert instances.auto_login_enabled("acct-2") is True


# ---------------------------------------------------------------- 启动器决策

def test_plan_enters_auto_login_accounts_without_picker():
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    cold = bootstrap.plan(None, running=False)
    assert cold["spawn"] == ["default"] and cold["enter"] is False

    instances.set_auto_login(ident, True)
    one = bootstrap.plan(None, running=False)
    assert one["spawn"] == [ident] and one["enter"] is True

    # 多个账号都勾了：各自开独立窗口，不再只拉起默认账号
    instances.set_auto_login("default", True)
    many = bootstrap.plan(None, running=False)
    assert set(many["spawn"]) == {"default", ident} and many["enter"] is True


def test_plan_still_wakes_running_account_without_enter():
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    instances.set_auto_login(ident, True)
    instances.mark_running(ident, pid=os.getpid())
    plan = bootstrap.plan(None, running=True)
    assert plan["spawn"] == [ident] and plan["enter"] is False


def test_entry_passes_enter_flag_to_spawn(monkeypatch):
    from rewards_assistant import __main__ as entry

    calls = []
    monkeypatch.setattr(bootstrap, "plan", lambda _: {
        "mode": "launcher", "spawn": ["acct-2"], "enter": True})
    monkeypatch.setattr(bootstrap, "spawn",
                        lambda ident, enter=False: calls.append((ident, enter)) or True)
    assert entry.main(["prog"]) == 0
    assert calls == [("acct-2", True)]


# ---------------------------------------------------------------- 开机自启

def test_autostart_command_fixes_account_and_enters_home(monkeypatch):
    monkeypatch.setenv(config.ENV_INSTANCE, "acct-2")
    cmd = autostart._launch_command()
    assert cmd[-4:] == ["--instance", "acct-2", "--enter", "--minimized"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert autostart._launch_command()[-4:] == [
        "--instance", "acct-2", "--enter", "--minimized"]


def test_autostart_of_default_account_also_fixes_its_id(monkeypatch):
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    cmd = autostart._launch_command()
    i = cmd.index("--instance")
    assert cmd[i + 1] == "default"
    assert cmd[i + 2:] == ["--enter", "--minimized"]


def test_autostart_style_argv_keeps_enter_and_instance(monkeypatch):
    """开机命令的参数在入口不被吞掉，最终确实直达该账号主页。"""
    from rewards_assistant import __main__ as entry
    import rewards_assistant.runtime.app as app_mod

    seen = {}
    monkeypatch.setattr(app_mod, "main",
                        lambda argv: seen.update(argv=list(argv)) or 0)
    cmd = autostart._launch_command()
    ident = cmd[cmd.index("--instance") + 1]
    assert entry.main(["prog", "--instance", ident,
                       "--enter", "--minimized"]) == 0
    assert "--enter" in seen["argv"] and "--minimized" in seen["argv"]
    assert os.environ.get(config.ENV_INSTANCE) == ident


# ---------------------------------------------------------------- 界面开关

def test_account_page_switch_writes_only_the_selected_account(qapp):
    from rewards_assistant.ui.account_page import AccountPage

    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    page = AccountPage()
    page.refresh()
    page._select(ident)
    assert page.auto_login_sw.isChecked() is False

    page.auto_login_sw.setChecked(True)
    assert instances.auto_login_enabled(ident) is True
    assert instances.auto_login_enabled("default") is False

    # 换选账号时开关跟着变，且不会把上一个账号的标记写错
    page._select("default")
    assert page.auto_login_sw.isChecked() is False
    page._select(ident)
    assert page.auto_login_sw.isChecked() is True
    page.deleteLater()


def test_settings_page_switch_writes_current_account(qapp):
    from rewards_assistant.core.config import Settings
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings())
    sw = win.settings_page.auto_login_sw
    assert sw.isChecked() is False
    sw.setChecked(True)
    assert instances.auto_login_enabled("default") is True
    # 外部改了标记后，回填要能同步，且全程阻断信号不回写
    instances.set_auto_login("default", False)
    win.settings_page.sync_from_settings()
    assert sw.isChecked() is False
    assert instances.auto_login_enabled("default") is False
    win.close()
    win.deleteLater()


# ---------------------------------------------------------------- 窗口行为

def test_window_keeps_close_button_and_disables_maximize(qapp):
    from PySide6.QtCore import Qt
    from rewards_assistant.core.config import Settings
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings())
    flags = int(win.windowFlags())
    # Windows 上系统菜单 / 关闭按钮必须显式保留，否则标题栏 X 会变灰
    assert flags & int(Qt.WindowType.WindowSystemMenuHint)
    assert flags & int(Qt.WindowType.WindowCloseButtonHint)
    assert not flags & int(Qt.WindowType.WindowMaximizeButtonHint)
    # 固定尺寸让窗口管理器从源头不提供最大化，不再「变大又缩回」
    assert win.minimumWidth() == win.maximumWidth() == 392
    assert win.minimumHeight() == win.maximumHeight() == 760
    win.close()
    win.deleteLater()


def test_window_state_change_restores_synchronously():
    src = _src("rewards_assistant/ui/main_window.py")
    body = src.split("def changeEvent", 1)[1].split("\n    def ", 1)[0]
    assert "QTimer.singleShot(0, self.showNormal)" not in body
    assert "self.showNormal()" in body and "_restoring_normal" in body
