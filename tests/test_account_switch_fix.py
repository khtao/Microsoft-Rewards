# -*- coding: utf-8 -*-
"""回归：首次打开时选择非默认账户，必须真的进入选中的账户。

修复前的复现链路：

1. 账户卡片里的头像 / 昵称 / 积分 / 单选圆点都是子控件，会吞掉鼠标按下；
   点击最显眼的位置反而选不中账号，``_selected`` 仍停在默认账号。
2. ``enter_account`` 无论选了谁都调用 ``show_home()``，把当前默认账号窗口
   切进主页，用户看到的就是「只打开了默认账号」。
3. 另起的新进程首屏又是账户选择页，还得再点一次「进入账户」。

修复后：卡片任意位置都能选中；新进程带 ``--enter`` 直接进主页；宿主进程
退出；启动器唤醒最近运行的账号而不是永远优先默认账号。所有账号地位相等。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from rewards_assistant.runtime import bootstrap; from rewards_assistant.core import config, instances

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    yield
    config.clear_path_cache()
    config._preferred_default_for.cache_clear()


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 卡片点选

def test_clicking_account_card_text_or_dot_selects_that_account(qapp):
    """点昵称 / 单选圆点也必须选中该账户，不能只剩默认账户被选中。"""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel
    from rewards_assistant.ui import theme
    from rewards_assistant.ui.account_page import AccountCard, _RadioDot

    theme.set_scheme("light")
    instances.ensure_current_meta()
    other = instances.create_instance("工作账号", "zh",
                                      icon="leaf", color="green")
    ident = str(other["id"])
    card = AccountCard(
        {"id": ident, "label": "工作账号", "available": 100, "today": 10,
         "icon": "leaf", "color": "green", "is_preferred_default": False},
        theme.current())
    got = []
    card.clicked.connect(got.append)

    name = next(w for w in card.findChildren(QLabel)
                if w.objectName() == "acctName")
    dot = next(w for w in card.findChildren(_RadioDot))
    for child in card.findChildren(QLabel) + card.findChildren(_RadioDot):
        assert child.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents), child

    QTest.mouseClick(name, Qt.MouseButton.LeftButton)
    QTest.mouseClick(dot, Qt.MouseButton.LeftButton)
    assert got == [ident, ident], got


def test_account_page_defaults_to_current_account_not_preferred(qapp):
    from rewards_assistant.ui.account_page import AccountPage

    instances.ensure_current_meta()
    other = instances.create_instance("工作账号", "zh")
    instances.set_default_instance(str(other["id"]))
    page = AccountPage()
    page.refresh()
    # 本窗口绑定的是 default；启动默认标记只是「下次点图标」的偏好，
    # 不该在账户选择页里把别的账号预选中。
    assert page._selected == config.instance_id() == "default"
    assert str(other["id"]) in [str(e["id"]) for e in instances.list_instances()]


# ---------------------------------------------------------------- 进入账户

def test_enter_account_never_falls_back_to_host_home(qapp, monkeypatch):
    """选非默认账户：另起进程 + 直接进主页；宿主窗口绝不切到默认账号主页。"""
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui import main_window as mw
    from rewards_assistant.ui import theme

    theme.set_scheme("light")
    instances.ensure_current_meta()
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])

    calls = []
    monkeypatch.setattr(
        instances, "launch_instance",
        lambda i, **kw: calls.append((i, kw)) or True)

    win = mw.ModernMainWindow(settings=Settings(), store=Store())
    assert win.stack.currentWidget() is win.account_page
    win.enter_account(ident)
    assert calls == [(ident, {"enter": True})], calls
    assert win.stack.currentWidget() is win.account_page, "不能进默认账号主页"
    assert "已打开账户" in win.account_page.status.text()

    # 有控制器时宿主进程退出，默认账号不会继续占着窗口 / 托盘。
    quits = []
    win.controller = SimpleNamespace(quit=lambda: quits.append("quit"))

    class _Timer:
        @staticmethod
        def singleShot(_delay, fn):
            fn()

    monkeypatch.setattr(mw, "QTimer", _Timer)
    win.enter_account(ident)
    assert quits == ["quit"]
    win.controller = None
    win.close()


def test_enter_account_failure_stays_on_account_page(qapp, monkeypatch):
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui import main_window as mw
    from rewards_assistant.ui import theme

    theme.set_scheme("light")
    instances.ensure_current_meta()
    other = instances.create_instance("工作账号", "zh")
    monkeypatch.setattr(instances, "launch_instance",
                        lambda i, **kw: False)
    win = mw.ModernMainWindow(settings=Settings(), store=Store())
    win.enter_account(str(other["id"]))
    assert win.stack.currentWidget() is win.account_page
    assert "失败" in win.account_page.status.text()
    win.close()


def test_enter_current_account_still_opens_home(qapp):
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui import main_window as mw
    from rewards_assistant.ui import theme

    theme.set_scheme("light")
    instances.ensure_current_meta()
    win = mw.ModernMainWindow(settings=Settings(), store=Store())
    win.enter_account(config.instance_id())
    assert win.stack.currentWidget() is win.home
    win.close()


# ---------------------------------------------------------------- 启动参数

def test_launch_instance_adds_enter_flag(monkeypatch):
    seen = {}
    monkeypatch.setattr(instances.subprocess, "Popen",
                        lambda cmd, **kw: seen.update(cmd=cmd) or object())
    assert instances.launch_instance("acct-2", enter=True) is True
    cmd = seen["cmd"]
    assert cmd[-1] == "--enter"
    assert cmd[cmd.index("--instance") + 1] == "acct-2"
    assert "--enter" not in instances.launch_command("acct-2")


def test_enter_flag_contract_in_app_and_entry():
    app = _src("rewards_assistant/runtime/app.py")
    assert 'self.start_enter = "--enter" in argv' in app
    assert "if self.start_enter:" in app and "self.window.show_home()" in app
    assert 'b"home" if self.start_enter else b"show"' in app
    assert 'if "home" in data:' in app
    inst = _src("rewards_assistant/core/instances.py")
    assert "enter: bool = False" in inst and 'cmd.append("--enter")' in inst
    assert "app_main(argv)" in _src("rewards_assistant/__main__.py")


def test_application_reads_enter_flag():
    from rewards_assistant.runtime.app import Application

    assert Application(["prog", "--enter"]).start_enter is True
    assert Application(["prog"]).start_enter is False


def test_entry_keeps_enter_flag_for_the_instance_process(monkeypatch):
    """--instance + --enter 必须原样交给 Application，不能在入口被吞掉。"""
    from rewards_assistant import __main__ as entry
    import rewards_assistant.runtime.app as app_mod

    seen = {}
    monkeypatch.setattr(
        app_mod, "main",
        lambda argv: seen.update(argv=list(argv)) or 0)
    assert entry.main(["prog", "--instance", "acct-2", "--enter"]) == 0
    assert "--enter" in seen["argv"]
    # 实例 id 在导入数据层之前已固定进环境变量，不必再重复传给应用。
    assert config.instance_id() == "acct-2"


# ---------------------------------------------------------------- 启动器

def test_launcher_wakes_most_recent_running_account_not_default():
    instances.ensure_current_meta()
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    instances.mark_running("default", pid=os.getpid())
    instances.mark_running(ident, pid=os.getpid())
    meta_path = config.instance_meta_path(ident)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["running_since"] = "2099-01-01T00:00:00"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    assert bootstrap.running_account_id() == ident
    assert bootstrap.plan(None, running=True)["spawn"] == [ident]


# ---------------------------------------------------------------- 账户页交互

def test_account_tabs_follow_stack(qapp):
    from PySide6.QtWidgets import QPushButton
    from rewards_assistant.ui.account_page import AccountPage

    instances.ensure_current_meta()
    page = AccountPage()
    page.refresh()
    page.tab_create.click()
    assert page.stack.currentIndex() == 1 and page.tab_create.isChecked()
    back = next(b for b in page.findChildren(QPushButton)
                if b.objectName() == "acctBack")
    back.click()
    assert page.stack.currentIndex() == 0
    assert page.tab_choose.isChecked() and not page.tab_create.isChecked()


def test_deleting_a_running_other_account_is_rejected():
    instances.ensure_current_meta()
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    instances.mark_running(ident, pid=os.getpid())
    assert instances.instance_running(ident) is True
    with pytest.raises(ValueError, match="正在运行"):
        instances.delete_instance(ident)
    assert config.instance_home(ident).is_dir()


def test_account_page_delete_blocks_running_other_account(qapp, monkeypatch):
    from rewards_assistant.ui.account_page import AccountPage

    instances.ensure_current_meta()
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    instances.mark_running(ident, pid=os.getpid())
    page = AccountPage()
    page.refresh()
    page._select(ident)
    asked = []
    monkeypatch.setattr(
        "rewards_assistant.ui.account_page.QMessageBox.question",
        staticmethod(lambda *a, **k: asked.append(1)))
    page._delete(ident)
    assert asked == [], "不该再弹删除确认框"
    assert "正在运行" in page.status.text()


# ---------------------------------------------------------------- 左上角身份

def test_home_topbar_shows_current_account_name(qapp):
    from rewards_assistant.ui import main_window as mw
    from rewards_assistant.ui import theme

    theme.set_scheme("light")
    instances.ensure_current_meta()
    instances.rename_instance("default", "主账号")
    app = SimpleNamespace(
        lang="zh", sync_now=lambda *a, **k: None,
        open_login=lambda: None, show_settings=lambda: None,
        primary_clicked=lambda: None, stop_running=lambda: None)
    home = mw.HomePage(app)
    assert home.title.text() == "主账号"
    assert not home.logo.pixmap().isNull()
    assert "积分管理助手" not in home.title.text()
    instances.rename_instance("default", "另一个账号")
    home.refresh_account_identity()
    assert home.title.text() == "另一个账号"
