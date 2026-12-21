# -*- coding: utf-8 -*-
"""QQ 式两处修订：独立的账号入口页 + 「已登录、不能重复登录」提示。

覆盖：
* 再启动类入口弹独立顶层窗口，主窗口页面栈 / 可见性完全不动；休眠期
  （window 为 None）同样有可见反馈；重复入口不新建第二个窗口；
* 入口页点「打开」：已在运行的账号明确提示并给切换旁路，未运行的账号
  才另起进程；切到已运行账号时只置前台、不改那个窗口的页面；
* 提示文案中英两版，取自账户页 i18n 表。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from rewards_assistant.core import config, instances
from rewards_assistant.runtime import app as app_mod

ROOT = Path(__file__).resolve().parents[1]
APP_SRC = (ROOT / "rewards_assistant" / "runtime" / "app.py").read_text("utf-8")


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    instances.ensure_current_meta()
    yield


def _controller():
    return app_mod.Application([])


def _conn(data: bytes):
    return SimpleNamespace(readAll=lambda: data, deleteLater=lambda: None,
                           disconnected=SimpleNamespace(
                               connect=lambda fn: None))


# ---------------------------------------------------------------- 独立入口页

def test_picker_is_independent_window_and_keeps_main_window_state(qapp):
    from rewards_assistant.core.config import APP_TITLE, Settings
    from rewards_assistant.ui.main_window import ModernMainWindow

    ctl = _controller()
    win = ModernMainWindow(settings=Settings())
    win.show()
    win.show_settings()
    ctl.window = win
    before = win.stack.currentWidget()
    visible = win.isVisible()

    ctl.show_picker()
    qapp.processEvents()
    page = ctl._picker
    assert page is not None
    assert page is not win.account_page
    assert page.parent() is None, "独立顶层窗口，不挂进主窗口页面栈"
    assert page.windowTitle() == APP_TITLE and page.width() == 392
    # 独立入口页与默认主界面完全同长宽（含 min==max 的固定约束）
    from rewards_assistant.ui import theme

    assert (page.width(), page.height()) == (theme.WINDOW_W, theme.WINDOW_H)
    assert page.minimumSize() == page.maximumSize()
    assert page.size() == win.size(), "与主窗口默认尺寸逐像素一致"
    assert page.isVisible()
    assert win.stack.currentWidget() is before, "原窗口页面栈不动"
    assert win.isVisible() is visible, "原窗口可见性不动"
    assert win.settings_page not in (None, page)

    ctl.show_picker()          # 再启动一次：唤起同一个入口页，不新建第二个
    assert ctl._picker is page

    page.close()
    qapp.processEvents()
    assert ctl._picker is None
    win.close()


def test_picker_works_when_main_window_is_in_sleep(qapp):
    """低内存休眠期 window 为 None、托盘隐藏，图标点击仍要有可见反馈。"""
    ctl = _controller()
    assert ctl.window is None and ctl.tray is None
    shown = []
    monkeypatch_free = ctl.show_window
    ctl.show_window = lambda: shown.append("show")
    ctl.show_picker()
    qapp.processEvents()
    assert ctl._picker is not None and ctl._picker.isVisible()
    assert shown == [], "入口页不通过 show_window 唤醒主面板"
    ctl.show_window = monkeypatch_free
    ctl._picker.close()
    qapp.processEvents()


def test_ipc_picker_payload_pops_independent_page(qapp):
    ctl = _controller()
    ctl._handle_ipc(_conn(b"picker"))
    qapp.processEvents()
    assert ctl._picker is not None and ctl._picker.isVisible()
    assert ctl.window is None and ctl.tray is None
    ctl._picker.close()
    qapp.processEvents()


# ---------------------------------------------------------------- 重复登录提示

class _FakeBox:
    Icon = SimpleNamespace(Information="information")
    ButtonRole = SimpleNamespace(AcceptRole="accept", RejectRole="reject")
    accept = True
    made: list = []

    def __init__(self, parent=None):
        self.parent, self.title, self.text, self.buttons = parent, "", "", []
        self.icon = None
        _FakeBox.made.append(self)

    def setIcon(self, icon): self.icon = icon
    def setWindowTitle(self, title): self.title = title
    def setText(self, text): self.text = text
    def addButton(self, text, role):
        btn = SimpleNamespace(text=text, role=role)
        self.buttons.append(btn)
        return btn
    def exec(self): pass
    def clickedButton(self):
        return self.buttons[0] if self.accept else self.buttons[1]


def test_duplicate_login_prompt_is_visible_and_bilingual(qapp, monkeypatch):
    from rewards_assistant.ui.account_page import ACCOUNT_I18N

    monkeypatch.setattr(app_mod, "QMessageBox", _FakeBox)
    _FakeBox.made.clear()
    ctl = _controller()
    _FakeBox.accept = True
    assert ctl._ask_duplicate_login("账号 1") is True
    box = _FakeBox.made[-1]
    assert box.title == ACCOUNT_I18N["zh"]["dup_title"] == "该账号已登录"
    assert "账号 1" in box.text and "不能重复打开" in box.text
    assert [b.text for b in box.buttons] == ["切换到它的窗口", "留在本页"]

    ctl.settings.set("ui_language", "English")
    _FakeBox.accept = False
    assert ctl._ask_duplicate_login("账号 1") is False
    assert _FakeBox.made[-1].title == ACCOUNT_I18N["en"]["dup_title"]
    assert "cannot be opened again" in _FakeBox.made[-1].text
    assert [b.text for b in _FakeBox.made[-1].buttons] == [
        "Switch to its window", "Stay here"]


def test_picker_enter_running_account_prompts_and_offers_switch(qapp,
                                                              monkeypatch):
    ctl = _controller()
    ctl.show_picker()
    qapp.processEvents()
    asked, switched, launched = [], [], []
    monkeypatch.setattr(ctl, "_ask_duplicate_login",
                        lambda label: asked.append(label) or True)
    monkeypatch.setattr(ctl, "_switch_to_running_account",
                        lambda i: switched.append(i))
    monkeypatch.setattr(instances, "instance_running", lambda i: True)
    monkeypatch.setattr(instances, "launch_instance",
                        lambda i, **kw: launched.append((i, kw)) or True)

    ctl._on_picker_enter("default")           # 本进程账号，已登录
    assert asked == ["账号 1"] and switched == ["default"]
    assert launched == [], "绝不重复打开同一个账号"

    monkeypatch.setattr(ctl, "_ask_duplicate_login",
                        lambda label: asked.append(label) or False)
    ctl._on_picker_enter("default")
    assert switched == ["default"] and launched == []
    assert ctl._picker is not None, "用户取消后仍留在入口页"
    ctl._picker.close()
    qapp.processEvents()


def test_picker_enter_idle_account_launches_and_closes(qapp, monkeypatch):
    ctl = _controller()
    ctl.show_picker()
    qapp.processEvents()
    launched, asked = [], []
    monkeypatch.setattr(instances, "instance_running", lambda i: False)
    monkeypatch.setattr(instances, "launch_instance",
                        lambda i, **kw: launched.append((i, kw)) or True)
    monkeypatch.setattr(ctl, "_ask_duplicate_login",
                        lambda label: asked.append(label) or True)
    ctl._on_picker_enter("acct-2")
    qapp.processEvents()
    assert launched == [("acct-2", {"enter": True})]
    assert asked == [], "未运行的账号不需要重复登录提示"
    assert ctl._picker is None


def test_picker_enter_launch_failure_keeps_page(qapp, monkeypatch):
    ctl = _controller()
    ctl.show_picker()
    qapp.processEvents()
    monkeypatch.setattr(instances, "instance_running", lambda i: False)
    monkeypatch.setattr(instances, "launch_instance", lambda i, **kw: False)
    ctl._on_picker_enter("acct-2")
    assert ctl._picker is not None
    assert "打开账户失败" in ctl._picker.status.text()
    ctl._picker.close()
    qapp.processEvents()


def test_switch_to_running_account_only_brings_to_front(qapp, monkeypatch):
    ctl = _controller()
    ctl.show_picker()
    qapp.processEvents()
    shown, launched = [], []
    monkeypatch.setattr(ctl, "show_window", lambda: shown.append("show"))
    monkeypatch.setattr(instances, "launch_instance",
                        lambda i, **kw: launched.append((i, kw)) or True)

    ctl._switch_to_running_account("default")
    qapp.processEvents()
    assert shown == ["show"] and launched == []
    assert ctl._picker is None

    ctl.show_picker()
    qapp.processEvents()
    ctl._switch_to_running_account("acct-2")
    qapp.processEvents()
    assert launched == [("acct-2", {})], \
        "不带 --enter：IPC 只发 show，不改那个窗口的页面栈"
    assert ctl._picker is None


def test_picker_wiring_contract():
    for token in ('self.start_picker = ("--picker" in argv or "--accounts" in argv)',
                  'payload = (b"picker" if self.start_picker else',
                  'if "picker" in data or "accounts" in data:',
                  'self.show_picker()',
                  'def _ask_duplicate_login(self, label: str) -> bool:',
                  'def _switch_to_running_account(self, ident: str) -> None:',
                  'def _on_picker_enter(self, ident: str) -> None:'):
        assert token in APP_SRC, token
    # 兼容旧报文，但绝不再把已有窗口切到账户页
    segment = APP_SRC[APP_SRC.index("def _handle_ipc"):APP_SRC.index("    # -------------------------------------------------- 再启动类入口")]
    assert "show_accounts()" not in segment


# ---------------------------------------------------------------- 无返回键

def test_picker_has_no_back_button(qapp):
    """独立入口页没有上级页面：返回键压根不创建，也不进依次出现清单。"""
    from PySide6.QtWidgets import QHBoxLayout

    ctl = _controller()
    ctl.show_picker()
    qapp.processEvents()
    page = ctl._picker
    assert page.standalone is True
    assert not hasattr(page, "back_btn"), "返回键不存在，而不只是隐藏"
    outer = page.layout()
    top = outer.itemAt(0).layout()
    assert isinstance(top, QHBoxLayout)
    widgets = [top.itemAt(i).widget() for i in range(top.count())]
    assert page.count_label in widgets
    assert not any(w is not None and w.objectName() == "calNavBtn"
                   for w in widgets), "顶部行没有任何翻页/返回样式按键"
    assert not any(w is not None and w.text() == "‹" for w in widgets)
    assert page.enter_widgets()[0] is page.count_label
    # 主窗口账户页的返回键不受影响
    from rewards_assistant.core.config import Settings
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings())
    assert win.account_page.standalone is False
    assert win.account_page.back_btn.text() == "‹"
    assert win.account_page.enter_widgets()[0] is win.account_page.back_btn
    win.close()
    page.close()
    qapp.processEvents()


def test_picker_back_request_is_not_wired_to_close():
    """独立页没有返回键触发信号，也不接「返回即关闭」。"""
    ctl = _controller()
    ctl.show_picker()
    page = ctl._picker
    assert "page.back_requested.connect(page.close)" not in APP_SRC
    assert "AccountPage(standalone=True)" in APP_SRC
    # 信号本身保留（类接口不变），但本页没有任何控件连到它
    assert not hasattr(page, "back_btn")
    ctl._close_picker()


def test_picker_uses_shared_window_size_source():
    """尺寸只在 theme 里定义一次，主窗口与入口页都引用它。"""
    from rewards_assistant.ui import theme

    mw = (ROOT / "rewards_assistant" / "ui" / "main_window.py").read_text("utf-8")
    assert (theme.WINDOW_W, theme.WINDOW_H) == (392, 760)
    assert "self.setFixedSize(theme.WINDOW_W, theme.WINDOW_H)" in mw
    assert "page.setFixedSize(theme.WINDOW_W, theme.WINDOW_H)" in APP_SRC
    assert "setMinimumHeight(480)" not in APP_SRC
    assert 'page.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)' in APP_SRC


# ---------------------------------------------------------------- 唤起链路兜底

def test_picker_ipc_payload_and_fallback_keys(monkeypatch):
    """首选 key 连不上时（判活失准），逐一试其它账号的 IPC 通道。"""
    from rewards_assistant.core import instances as _instances

    calls, connected, sent = [], [], []

    class _Socket:
        def __init__(self):
            calls.append([])
        def connectToServer(self, key): calls[-1].append(key)
        def waitForConnected(self, ms):
            ok = len(calls) >= 2   # 第一次（本账号）失败，第二次成功
            connected.append(ok)
            return ok
        def write(self, data): sent.append(bytes(data))
        def flush(self): pass
        def waitForBytesWritten(self, ms): return True
        def disconnectFromServer(self): pass

    monkeypatch.setattr(app_mod, "QLocalSocket", _Socket)
    monkeypatch.setattr(app_mod, "QLocalServer",
                        SimpleNamespace(removeServer=lambda key: None))
    monkeypatch.setattr(_instances, "account_summaries",
                        lambda: [{"id": "default"}, {"id": "acct-2"}])

    ctl = _controller()
    ctl.start_picker = True
    assert ctl._already_running() is True
    assert calls[0] == [app_mod.single_instance_key()]
    assert calls[1] == [app_mod.single_instance_key("acct-2")]
    assert sent == [b"picker"], "兜底通道也发 picker，绝不退化成 show"
    assert "def _send_ipc" in APP_SRC
