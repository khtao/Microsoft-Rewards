# -*- coding: utf-8 -*-
"""托盘右键菜单显示当前账户昵称。

覆盖：
* 菜单第一项是当前账号昵称，只读不可点，后面用分隔线与 4 个动作项分开；
* 昵称取 ``instance_label()`` 单一真源，改名后菜单弹出即刷新；
* 销毁托盘 / 低内存休眠时不残留标题引用；托盘图标仍不设悬浮提示。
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


class _FakeTray:
    def __init__(self, *_a, **_kw):
        self.activated = SimpleNamespace(connect=lambda fn: None)
        self.menu = None
        self.hidden = False

    @staticmethod
    def isSystemTrayAvailable():
        return True

    def setContextMenu(self, menu): self.menu = menu
    def show(self): pass
    def hide(self): self.hidden = True
    def deleteLater(self): pass


class _StubWindow(__import__("PySide6.QtWidgets", fromlist=["QWidget"]).QWidget):
    def __init__(self):
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QPushButton

        super().__init__()
        self.act_sync = QAction("立即同步", self)
        self.quick = SimpleNamespace(tasks_btn=QPushButton("自动完成任务", self))
        self._stopping = False

    def stop_running(self): pass


def _controller(qapp, monkeypatch):
    from PySide6.QtWidgets import QMenu

    ctl = SimpleNamespace(
        tray=None, _tray_menu=None, _tray_title=None,
        act_tray_sync=None, act_tray_run=None,
        notifier=SimpleNamespace(attach=lambda t: None),
        _log=lambda msg: None, window=_StubWindow(),
        auto_running=lambda: False,
        show_window=lambda: None, quit=lambda: None,
        _on_tray_run=lambda: None, _on_tray_activated=lambda reason: None,
        tray_enabled=lambda: True)
    ctl._build_tray = lambda: app_mod.Application._build_tray(ctl)
    ctl._destroy_tray = lambda: app_mod.Application._destroy_tray(ctl)
    ctl.update_tray_actions = lambda: app_mod.Application.update_tray_actions(ctl)
    monkeypatch.setattr(app_mod, "QSystemTrayIcon", _FakeTray)
    assert QMenu is not None
    return ctl


def test_tray_menu_title_is_current_account_name(qapp, monkeypatch):
    from rewards_assistant.core.config import instance_label

    ctl = _controller(qapp, monkeypatch)
    ctl._build_tray()
    menu = ctl._tray_menu
    assert menu is ctl.tray.menu
    acts = menu.actions()
    assert ctl._tray_title is acts[0]
    assert acts[0].text() == instance_label() == "账号 1"
    assert not acts[0].isEnabled(), "昵称只是标题，不是可点动作"
    assert acts[1].isSeparator(), "标题与动作组之间有分隔线"
    assert [a.text() for a in acts[2:]] == [
        "显示主页面", "立即同步", "自动完成任务", "退出"]
    assert "self.tray.setToolTip(" not in APP_SRC


def test_tray_title_refreshes_after_rename(qapp, monkeypatch):
    ctl = _controller(qapp, monkeypatch)
    ctl._build_tray()
    assert ctl._tray_title.text() == "账号 1"
    instances.rename_instance("default", "旅行账号")
    # 菜单 aboutToShow 已接到 update_tray_actions：弹出即读到新昵称
    assert "menu.aboutToShow.connect(self.update_tray_actions)" in APP_SRC
    ctl.update_tray_actions()
    assert ctl._tray_title.text() == "旅行账号"
    assert ctl._tray_menu.actions()[0].text() == "旅行账号"


def test_destroy_and_sleep_clear_title_reference(qapp, monkeypatch):
    ctl = _controller(qapp, monkeypatch)
    ctl._build_tray()
    assert ctl._tray_title is not None
    ctl._destroy_tray()
    assert ctl._tray_title is None and ctl._tray_menu is None
    assert APP_SRC.count("self._tray_title = None") == 2, \
        "销毁托盘与低内存休眠两处都要清空引用"


def test_title_uses_the_single_label_source():
    assert "self._tray_title = menu.addAction(instance_label())" in APP_SRC
    assert "title.setText(instance_label())" in APP_SRC
    assert 'getattr(self, "_tray_title", None)' in APP_SRC
