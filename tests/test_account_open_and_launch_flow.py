# -*- coding: utf-8 -*-
"""账户页两键同款并列 + 「打开」分流 + 冷启动直达账户设置页。

覆盖：
* 「+」与「打开」是同一行里两个分开的按键，共用一条 QSS、同高、不重叠；
* 从运行中账户进入账户设置页：选当前账号直接返回；选运行中的别的账号
  弹出那个窗口且不关闭当前窗口；选未运行的账号另起进程也不关当前窗口；
* 无运行中账号时，有自动登录账号就自动进入，否则显示账户设置页；
* 有运行中账号时，本次打开带 ``--picker`` 弹出独立的账号入口页
  （IPC 的 "picker" 消息不动已有窗口的页面栈）。
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from rewards_assistant.core import config, instances
from rewards_assistant.runtime import bootstrap

ROOT = Path(__file__).resolve().parents[1]


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    instances.ensure_current_meta()
    yield


def _window():
    from rewards_assistant.core.config import Settings
    from rewards_assistant.ui.main_window import ModernMainWindow

    return ModernMainWindow(settings=Settings())


# ---------------------------------------------------------------- 两个按键

def test_add_and_open_are_two_separate_buttons_with_the_same_style(qapp):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton

    from rewards_assistant.ui.account_page import AccountPage
    from rewards_assistant.ui import theme

    page = AccountPage()
    page.refresh()
    page.show()
    qapp.processEvents()
    row = page.actions_row
    assert isinstance(row, QHBoxLayout)
    a, b = page.add_btn, page.enter_btn
    assert isinstance(a, QPushButton) and isinstance(b, QPushButton)
    assert row.itemAt(0).widget() is a and row.itemAt(1).widget() is b
    assert a.text() == "+" and b.text() == "打开"
    assert (a.height(), b.height()) == (36, 36)
    assert row.spacing() == 8
    assert b.geometry().left() >= a.geometry().right(), \
        "两个按键分开排布，不重叠"
    assert a.geometry().top() == b.geometry().top()
    # 都不再是 cards_lay 的直接子控件，也不再绝对定位
    direct = [page.cards_lay.itemAt(i).widget()
              for i in range(page.cards_lay.count())]
    assert a not in direct and b not in direct
    src = _src("rewards_assistant/ui/account_page.py")
    assert "_place_open_button" not in src and "CARD_OPEN_MARGIN" not in src
    css = theme.stylesheet()
    assert "QPushButton#acctAdd, QPushButton#acctOpen {" in css, \
        "两个按键共用同一条样式规则"
    assert "QPushButton#acctAdd:hover, QPushButton#acctOpen:hover" in css
    assert 'QPushButton#acctAdd[hero=' not in css
    page.deleteLater()


def test_open_button_stays_available_while_editor_is_open(qapp):
    """两个按键彼此独立：展开编辑区只隐藏「+」，「打开」仍在。"""
    page = __import__("rewards_assistant.ui.account_page",
                      fromlist=["x"]).AccountPage()
    page.refresh()
    page.show()
    qapp.processEvents()
    page.add_btn.click()
    assert page.add_btn.isHidden()
    assert page.enter_btn.isVisible(), "打开键不再跟着加号一起隐藏"
    page.deleteLater()


# ---------------------------------------------------------------- 打开分流

def test_opening_current_account_returns_without_launch(qapp, monkeypatch):
    win = _window()
    win.show_settings()
    called = []
    monkeypatch.setattr(instances, "launch_instance",
                        lambda *a, **k: called.append(a) or True)
    assert win.stack.currentWidget() is win.settings_page
    win.show_accounts()          # 从设置页的「账号设置」进入
    win.enter_account("default")
    assert called == [], "当前账号已在运行，直接返回，不起新进程"
    assert win.stack.currentWidget() is win.settings_page, \
        "直接返回进来之前的页面"
    win.close()


def test_opening_running_other_account_pops_it_without_closing_host(qapp,
                                                                   monkeypatch):
    win = _window()
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    calls, quits = [], []
    monkeypatch.setattr(instances, "instance_running", lambda i: True)
    monkeypatch.setattr(instances, "launch_instance",
                        lambda i, **kw: calls.append((i, kw)) or True)
    win.controller = SimpleNamespace(quit=lambda: quits.append("quit"))
    win.enter_account(ident)
    assert calls == [(ident, {"enter": True})], \
        "运行中的账号由它自己的单实例 IPC 唤到前台"
    assert quits == [], "绝不把当前账户关掉再打开选中的账户"
    assert "已弹出账户" in win.account_page.status.text()
    assert win.stack.currentWidget() is win.account_page
    win.controller = None
    win.close()


def test_opening_idle_other_account_keeps_host_window(qapp, monkeypatch):
    win = _window()
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    calls, quits = [], []
    monkeypatch.setattr(instances, "instance_running", lambda i: False)
    monkeypatch.setattr(instances, "launch_instance",
                        lambda i, **kw: calls.append((i, kw)) or True)
    win.controller = SimpleNamespace(quit=lambda: quits.append("quit"))
    win.enter_account(ident)
    assert calls == [(ident, {"enter": True})]
    assert quits == []
    assert "已打开账户" in win.account_page.status.text()
    win.controller = None
    win.close()


# ---------------------------------------------------------------- 冷启动

def test_cold_start_without_running_accounts():
    # 没有自动登录账号 → 首个账号显示账户设置页（首屏）
    plan = bootstrap.plan(None, running=False)
    assert plan["spawn"] == ["default"]
    assert plan["enter"] is False and not plan.get("picker", False)

    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    instances.set_auto_login(ident, True)
    plan = bootstrap.plan(None, running=False)
    assert plan["spawn"] == [ident] and plan["enter"] is True, \
        "有自动登录账号时自动进入该账号"
    assert not plan.get("picker", False)


def test_cold_start_with_running_account_opens_picker():
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    instances.set_auto_login(ident, True)   # 自动登录也不能抢在入口页前面
    instances.mark_running(ident, pid=os.getpid())
    plan = bootstrap.plan(None, running=True)
    assert plan["spawn"] == [ident]
    assert plan["enter"] is False and plan["picker"] is True
    assert not plan.get("accounts", False)


def test_spawn_passes_picker_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(bootstrap.subprocess, "Popen",
                        lambda cmd, **kw: calls.append(cmd) or object())
    assert bootstrap.spawn("acct-2", picker=True) is True
    assert calls[0][-3:] == ["--instance", "acct-2", "--picker"]
    assert bootstrap.spawn("acct-2", enter=True, picker=True) is True
    assert calls[1][-3:] == ["--instance", "acct-2", "--enter"], \
        "enter 优先，--picker 与 --enter 互斥"


def test_entry_forwards_picker_flag(monkeypatch):
    from rewards_assistant import __main__ as entry

    calls = []
    monkeypatch.setattr(bootstrap, "plan", lambda _: {
        "mode": "launcher", "spawn": ["acct-2"], "enter": False,
        "picker": True})
    monkeypatch.setattr(
        bootstrap, "spawn",
        lambda ident, enter=False, picker=False:
        calls.append((ident, enter, picker)) or True)
    assert entry.main(["prog"]) == 0
    assert calls == [("acct-2", False, True)]


def test_picker_ipc_never_touches_existing_window():
    import rewards_assistant.runtime.app as app_mod

    app = app_mod.Application
    src = _src("rewards_assistant/runtime/app.py")
    assert 'self.start_picker = ("--picker" in argv or "--accounts" in argv)' in src
    assert '"--accounts")]' in src, "内部参数不交给 Qt 解析"
    assert 'payload = (b"picker" if self.start_picker else' in src

    picked, shown, pages, home = [], [], [], []
    fake = SimpleNamespace(
        window=SimpleNamespace(show_accounts=lambda: pages.append("accounts"),
                               show_home=lambda: home.append("home")),
        show_picker=lambda: picked.append("picker"),
        show_window=lambda: shown.append("show"))

    def conn(data):
        return SimpleNamespace(readAll=lambda: data, deleteLater=lambda: None,
                               disconnected=SimpleNamespace(
                                   connect=lambda fn: None))

    app._handle_ipc(fake, conn(b"picker"))
    app._handle_ipc(fake, conn(b"accounts"))       # 旧报文按同义兼容
    assert picked == ["picker", "picker"]
    assert shown == [] and pages == [] and home == [], \
        "已有窗口既不切页也不被唤起"

    app._handle_ipc(fake, conn(b"home"))
    assert shown == ["show"] and home == ["home"]
    app._handle_ipc(fake, conn(b"show"))
    assert shown == ["show", "show"]
    assert picked == ["picker", "picker"]


# ---------------------------------------------------------------- 入口页唤起链路

def test_entry_keeps_picker_flag_for_app_main(monkeypatch):
    """``--picker`` 必须透传给 app_main：被参数解析吞掉就退化成普通唤起。"""
    from rewards_assistant import __main__ as entry
    from rewards_assistant.runtime import app as app_mod

    seen = []
    monkeypatch.setattr(app_mod, "main", lambda argv: seen.append(argv) or 0)
    monkeypatch.setattr(bootstrap, "migrate_layout", lambda: None)
    monkeypatch.setattr(instances, "ensure_current_meta", lambda: None)
    monkeypatch.setattr("rewards_assistant.core.config.set_instance_id",
                        lambda raw: raw)
    import rewards_assistant.core.state as state
    monkeypatch.setattr(state, "ensure", lambda: None)
    monkeypatch.setattr(state, "migrate_legacy", lambda: None)

    assert entry.main(["prog", "--instance", "acct-2", "--picker"]) == 0
    assert seen and "--picker" in seen[0], \
        "--picker 丢了，独立入口页永远弹不出来"
    assert "--instance" not in seen[0]
    # 旧版参数仍然被丢弃，不影响新链路
    assert "--auto-login" not in seen[0] and "--show-login" not in seen[0]


def test_picker_payload_reaches_show_picker():
    """完整报文链路：start_picker → "picker" → _handle_ipc → show_picker。"""
    import rewards_assistant.runtime.app as app_mod

    ctl = app_mod.Application(["prog", "--picker"])
    assert ctl.start_picker is True
    src = _src("rewards_assistant/__main__.py")
    assert 'if arg in ("--auto-login", "--show-login"):' in src
    assert '"--picker"' not in src.split("if arg in (")[1].split(")")[0]

    popped = []
    fake = SimpleNamespace(show_picker=lambda: popped.append(True))
    conn = SimpleNamespace(readAll=lambda: b"picker",
                           deleteLater=lambda: None,
                           disconnected=SimpleNamespace(
                               connect=lambda fn: None))
    app_mod.Application._handle_ipc(fake, conn)
    assert popped == [True]
