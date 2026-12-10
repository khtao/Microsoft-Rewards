# -*- coding: utf-8 -*-
"""主页纵向间距收紧 + 「数据以官网为准」固定在内容区最下面的回归。

只验证真实控件布局行为，不涉及 README / 演示素材。
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QScrollArea  # noqa: E402

from rewards_assistant.ui import main_window as mw  # noqa: E402
from rewards_assistant.ui import theme  # noqa: E402


@pytest.fixture
def home(qapp):
    theme.set_scheme("light")
    app = SimpleNamespace(
        lang="zh", sync_now=lambda *a, **k: None,
        open_login=lambda: None, show_settings=lambda: None,
        primary_clicked=lambda: None, stop_running=lambda: None)
    page = mw.HomePage(app)
    yield page
    page.deleteLater()
    theme.set_scheme("light")


def _content_layout(page):
    scroll = page.findChild(QScrollArea)
    return scroll.widget().layout()


def test_home_vertical_spacing_is_tight(home):
    lay = _content_layout(home)
    assert lay.spacing() <= 8
    assert lay.contentsMargins().bottom() <= 12
    # 任务卡与分组列表都比通用 Card 更紧凑
    assert home.task_card.layout().spacing() <= 6
    assert home.task_card._content_lay.spacing() <= 6
    assert home.groups_lay.spacing() <= 8


def test_official_data_note_is_the_last_widget(home):
    lay = _content_layout(home)
    widgets = [lay.itemAt(i).widget() for i in range(lay.count())
               if lay.itemAt(i).widget() is not None]
    assert widgets[-1] is home.note
    assert home.note.text() == "数据以官网为准"
    # 说明不再夹在主按钮和任务卡之间
    assert widgets[widgets.index(home.primary) + 1] is not home.note
