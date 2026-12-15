# -*- coding: utf-8 -*-
"""账户切换页单页化：状态标签、账号设置入口、返回主界面、只读取状态。

只测实质性行为：只读状态判据、卡片文案、页面栈切换。不涉及文档 / 演示素材。
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

from rewards_assistant.core import config, instances  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    instances.ensure_current_meta()
    yield
    config._preferred_default_for.cache_clear()


# ---------------------------------------------------------------- 三态只读判据

def test_status_distinguishes_initialized_running_and_logged_in():
    from rewards_assistant.core import credentials, state

    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    st = instances.account_status(ident)
    assert st == {"initialized": False, "running": False, "logged_in": False}

    home = config.instances_root() / ident
    db = home / "rewards.db"
    conn = sqlite3.connect(str(db))
    conn.execute(state.KV_SCHEMA)
    conn.execute(
        "INSERT INTO kv (key, value, updated_at) VALUES (?, ?, ?)",
        (state.K_CREDENTIALS, b"HSAC1" + b"D" + b"x" * 32, "2026-01-01T00:00:00"))
    conn.commit()
    conn.close()
    instances.mark_running(ident, pid=os.getpid())

    st = instances.account_status(ident)
    assert st == {"initialized": True, "running": True, "logged_in": True}
    assert instances.account_status("default")["logged_in"] is False

    # 统一状态库里没有凭证时，旧版独立凭证文件也算已登录
    conn = sqlite3.connect(str(db))
    conn.execute("DELETE FROM kv WHERE key = ?", (state.K_CREDENTIALS,))
    conn.commit()
    conn.close()
    (home / credentials.FILENAME).write_bytes(b"HSAC1" + b"X" + b"y" * 32)
    assert instances.account_status(ident)["logged_in"] is True
    (home / credentials.FILENAME).unlink()
    assert instances.account_status(ident)["logged_in"] is False

    rows = {str(e["id"]): e for e in instances.account_summaries()}
    assert rows[ident]["initialized"] is True
    assert rows[ident]["running"] is True and rows[ident]["logged_in"] is False
    assert "available" in rows[ident] and "today" in rows[ident]


def test_status_never_creates_or_writes_other_accounts_db():
    from rewards_assistant.core.storage import Store

    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    Store()                                  # 只初始化当前账号
    db = config.instances_root() / ident / "rewards.db"
    assert not db.exists()
    for _ in range(3):
        instances.account_summaries()
    assert not db.exists(), "只读判据不能替别的账号建库"
    assert config.instances_root().is_dir()


# ---------------------------------------------------------------- 卡片状态文案

def _state_text(card) -> str:
    from PySide6.QtWidgets import QLabel

    return next(w.text() for w in card.findChildren(QLabel)
                if w.objectName() == "acctState")


def test_cards_show_running_and_login_states(qapp):
    from rewards_assistant.ui import theme
    from rewards_assistant.ui.account_page import AccountPage

    theme.set_scheme("light")
    other = instances.create_instance("工作账号", "zh")
    ident = str(other["id"])
    home = config.instances_root() / ident
    conn = sqlite3.connect(str(home / "rewards.db"))
    conn.commit()
    conn.close()
    instances.mark_running(ident, pid=os.getpid())

    page = AccountPage()
    page.refresh()
    running_card = next(c for c in page._cards if c.ident == ident)
    idle_card = next(c for c in page._cards if c.ident == "default")
    assert _state_text(running_card) == "运行中  ·  未登录"
    assert _state_text(idle_card) == "未运行  ·  未登录"
    page.deleteLater()
    theme.set_scheme("light")


# ---------------------------------------------------------------- 页面栈切换

def test_settings_entry_opens_account_page_and_back_restores_the_same_state(qapp):
    from PySide6.QtWidgets import QScrollArea
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui import theme
    from rewards_assistant.ui.main_window import ModernMainWindow

    theme.set_scheme("light")
    win = ModernMainWindow(settings=Settings(), store=Store())
    win.show()
    win.show_settings()
    assert win.stack.currentWidget() is win.settings_page
    bar = win.settings_page.findChild(QScrollArea).verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    saved_scroll = bar.value()
    saved_switch = win.settings_page.auto_login_sw.isChecked()
    win.settings_page.account_settings_btn.click()
    assert win.stack.currentWidget() is win.account_page
    assert win.account_page.back_btn.objectName() == "acctBack"
    win.account_page.back_btn.click()
    assert win.stack.currentWidget() is win.settings_page, "返回到刚才的账号设置状态"
    assert win.settings_page.findChild(QScrollArea).verticalScrollBar().value() == saved_scroll
    assert win.settings_page.auto_login_sw.isChecked() == saved_switch
    win.close()
    win.deleteLater()
    theme.set_scheme("light")


def test_removed_controls_are_gone_from_settings(qapp):
    from PySide6.QtWidgets import QLineEdit, QPushButton
    from rewards_assistant.core.config import Settings
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings())
    page = win.settings_page
    assert not hasattr(page, "env_name")
    assert [e for e in page.findChildren(QLineEdit)] == [page.time_input]
    texts = [b.text() for b in page.findChildren(QPushButton)]
    assert "新建账号" not in texts and "切换账户" not in texts
    assert "账号设置" in texts
    env_src = (ROOT / "rewards_assistant" / "ui" /
               "main_window.py").read_text("utf-8")
    assert "def new_instance(" not in env_src
    win.close()
    win.deleteLater()
