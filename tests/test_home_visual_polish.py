# -*- coding: utf-8 -*-
"""主界面显示效果回归：顶栏、滚动条、波浪、任务行、账户页简洁风格。

对应「按目标截图调整主界面」与「账户选择页去掉多余小字注释」两件事。
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QLabel, QScrollArea, QToolButton  # noqa: E402

from rewards_assistant.ui.modern import theme  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WIN = "rewards_assistant/ui/modern/main_window.py"
WIDGETS = "rewards_assistant/ui/modern/widgets.py"
PAGE = "rewards_assistant/ui/modern/account_page.py"


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    """非默认账号环境：正好能验证顶栏不再拼账号名。"""
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("MS_REWARDS_INSTANCE", "acct-2")
    from rewards_assistant import config, instances
    from rewards_assistant.config import Settings
    from rewards_assistant.storage import Store
    from rewards_assistant.ui.modern import theme as th
    from rewards_assistant.ui.modern.main_window import ModernMainWindow

    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    instances.ensure_current_meta()
    th.set_scheme("light")
    w = ModernMainWindow(settings=Settings(), store=Store())
    yield w
    w.close()
    config._preferred_default_for.cache_clear()


# ---------------------------------------------------------------- 顶栏

def test_topbar_does_not_append_account_name(window):
    src = _src(WIN)
    assert 'badge = QLabel("· " + instance_label())' not in src
    assert "is_default_instance" not in src
    labels = [x.text() for x in window.home.findChildren(QLabel)
              if x.objectName() == "tiny"]
    assert not any("acct-2" in t or "·" in t for t in labels), labels
    assert window.home.title.objectName() == "topTitle"


# ---------------------------------------------------------------- 滚动条

def test_home_vertical_scrollbar_is_hidden(window):
    sa = window.home.findChild(QScrollArea)
    assert sa is not None
    assert sa.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert sa.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert not sa.verticalScrollBar().isVisible()


# ---------------------------------------------------------------- 背景 / 配色

def test_wave_keeps_right_top_blue_and_no_hard_white_gap():
    src = _src(WIN)
    # 左半顶部整片留底色，波浪从中段起势；两层同向重叠不留硬边空白。
    assert "upper_path.lineTo(0.45 * w, 0)" in src
    assert "upper_path.moveTo(0, 0)" in src
    assert "45 if dark else 140" in src
    assert "12 if dark else 25" in src
    assert "theme.scheme() == \"dark\"" in src


def test_ring_track_is_pale_blue_instead_of_grey():
    assert theme.LIGHT["track"] == "#e7eefb"


def test_pending_task_rows_share_the_green_palette():
    src = _src(WIDGETS)
    assert 'colors["check"], hollow=not done' in src
    assert 'colors["muted"]' not in src
    css = theme.stylesheet()
    seg = css[css.index("QFrame#taskRowPending"):].split("}")[0]
    assert theme.LIGHT["success_soft"] in seg, seg


# ---------------------------------------------------------------- 账户页

def test_account_page_has_no_resident_explanatory_small_text():
    src = _src(PAGE)
    for gone in (
        "多账户积分管理 · 轻松切换 · 即开即用",
        "选择一个账户继续使用",
        "创建一个新账户",
        "每个账户的积分、设置与登录状态都独立保存在本机",
        "重命名 · 更换图标",
        "调整显示顺序",
        "移除不需要的账户",
        'setText(f"{text}\\n{sub}")',
        "返回选择账户",
        "lay.addWidget(scroller, 1)",
    ):
        assert gone not in src, gone
    # 必要的功能引导只留输入框占位文案与「头像」标签
    assert 'setPlaceholderText("账户名称（如：工作账号）")' in src
    assert 'QLabel("头像")' in src
    assert "b.setText(text)" in src
    assert "lay.addStretch(1)" in src


def test_account_page_tools_are_single_line(window):
    page = window.account_page
    page.refresh()
    labels = [b.text() for b in page.findChildren(QToolButton)
              if b.objectName() == "acctTool"]
    assert labels == ["管理账户", "账户排序", "删除账户"], labels
    assert all("\n" not in t for t in labels)
    assert page.cards_scroller.verticalScrollBarPolicy() == \
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff


def test_account_page_list_height_follows_card_count(window):
    page = window.account_page
    page.refresh()
    n = len(page._cards)
    assert n >= 1
    want = min(300, max(70, n * 62 + max(0, n - 1) * 8 + 6))
    assert page.cards_scroller.height() == want
