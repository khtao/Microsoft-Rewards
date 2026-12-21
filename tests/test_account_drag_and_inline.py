# -*- coding: utf-8 -*-
"""账户切换页：删除顶部品牌区、拖卡片排序、内联管理、返回来源页状态。

只测实质性行为：拖放落位 API、放置区事件、内联编辑生效、页面层级结构。
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

from rewards_assistant.core import config, instances  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    config.clear_path_cache()
    instances.ensure_current_meta()
    yield


def _page():
    from rewards_assistant.ui.account_page import AccountPage

    page = AccountPage()
    page.refresh()
    return page


# ---------------------------------------------------------------- 顶部结构

def test_no_brand_block_and_cards_follow_back_button(qapp):
    from PySide6.QtWidgets import QLabel, QScrollArea

    page = _page()
    texts = [w.text() for w in page.findChildren(QLabel)]
    assert "积分管理助手" not in texts
    assert "选择一个账户继续使用" not in texts
    assert not [w for w in page.findChildren(QLabel)
                if w.objectName() in ("acctTitle", "acctSection")]
    outer = page.layout()
    # 顶层布局只有：返回行、内容布局、状态行；品牌图标和标题都删掉了
    assert outer.count() == 3
    top = outer.itemAt(0).layout()
    assert page.back_btn in [top.itemAt(i).widget() for i in range(top.count())]
    body = outer.itemAt(1).layout()
    assert isinstance(body.itemAt(0).widget(), QScrollArea), \
        "账号列表紧挨着返回按键"
    assert page.layout().spacing() <= 12
    page.deleteLater()


# ---------------------------------------------------------------- 拖放排序

def test_move_account_to_reorders_and_persists_order():
    a = instances.create_instance("甲", "zh")
    b = instances.create_instance("乙", "zh")
    before = [str(e["id"]) for e in instances.list_instances()]
    assert instances.move_account_to(str(b["id"]), 0) is True
    after = [str(e["id"]) for e in instances.list_instances()]
    assert after == [str(b["id"]), before[0], str(a["id"])], after
    assert instances.move_account_to(str(b["id"]), 0) is False, "没变化就不写盘"
    assert instances.move_account_to(str(b["id"]), 99) is True
    assert [str(e["id"]) for e in instances.list_instances()][-1] == str(b["id"])


def test_drop_event_on_host_reorders_cards(qapp):
    from PySide6.QtCore import QMimeData, QPointF, Qt
    from PySide6.QtGui import QDropEvent
    from rewards_assistant.ui.account_page import DRAG_MIME

    made = instances.create_instance("乙", "zh")
    page = _page()
    assert [c.ident for c in page._cards] == ["default", str(made["id"])]

    mime = QMimeData()
    mime.setData(DRAG_MIME, str(made["id"]).encode("utf-8"))
    # 落点设在第一张卡的上半部分 → 插到它前面
    y = page._cards[0].geometry().top() + 2
    event = QDropEvent(QPointF(10, y), Qt.DropAction.MoveAction,
                       mime, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    page.cards_host.dropEvent(event)
    assert [c.ident for c in page._cards] == [str(made["id"]), "default"]
    assert page._drop_hint == -1
    assert "已调整账户顺序" in page.status.text()
    page.deleteLater()


def test_card_drag_requires_movement_and_carries_its_id(qapp, monkeypatch):
    """按下只选中；拖过阈值才起 QDrag，mime 里带自己的账号 id。"""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from rewards_assistant.ui.account_page import AccountCard, DRAG_MIME

    class Mouse:
        """卡片只用到 position() / buttons()，替身比构造 QMouseEvent 更稳。"""

        def __init__(self, x: int, held: bool):
            self._pos = QPointF(x, 10)
            self._held = held

        def position(self) -> QPointF:
            return self._pos

        def buttons(self):
            return (Qt.MouseButton.LeftButton if self._held
                    else Qt.MouseButton.NoButton)

    page = _page()
    card = page._cards[0]
    captured = {}

    class FakeDrag:
        def __init__(self, _source):
            pass

        def setMimeData(self, mime):
            captured["mime"] = mime

        def setPixmap(self, _pm):
            pass

        def setHotSpot(self, _pt):
            assert isinstance(_pt, QPoint)

        def exec(self, _action):
            captured["exec"] = True

    monkeypatch.setattr("rewards_assistant.ui.account_page.QDrag", FakeDrag)
    card.mousePressEvent(Mouse(10, True))
    card.mouseMoveEvent(Mouse(13, True))
    assert "exec" not in captured, "轻碰不该起拖"
    card.mouseMoveEvent(Mouse(30, True))
    assert captured.get("exec") is True
    assert bytes(captured["mime"].data(DRAG_MIME)).decode() == card.ident
    assert isinstance(card, AccountCard)
    page.deleteLater()


def test_no_sort_tool_or_bottom_tools_and_card_buttons_replaced_them(qapp):
    from PySide6.QtWidgets import QLabel, QPushButton, QToolButton

    page = _page()
    assert not [b for b in page.findChildren(QToolButton)
                if b.objectName() in ("acctTool", "acctMove")]
    assert not hasattr(page, "_reorder")
    assert not hasattr(page, "_on_tool")
    for card in page._cards:
        btns = [b for b in card.findChildren(QPushButton)
                if b.objectName() == "acctCardBtn"]
        assert [b.property("kind") for b in btns] == ["manage", "delete"]
        assert [b.text() for b in btns] == ["管理账户", "删除账户"]
        assert not hasattr(card, "dot"), "单选圆点已删除"
        grid = card.layout()
        assert grid.rowCount() == 2 and grid.columnCount() == 3, \
            "统一 3 列 × 2 行网格"
        first = grid.itemAtPosition(0, 0).layout()
        assert first is card.first_col and first.count() == 4, \
            "首列是跨两行的等间距竖排"
        assert first.itemAt(1).widget() is card.findChildren(QLabel)[0], \
            "头像在首列第一项"
        assert [grid.itemAtPosition(r, 2).widget().property("kind")
                for r in (0, 1)] == ["manage", "delete"], \
            "两个操作键固定在末列的两行"
        assert not hasattr(card, "divider"), "参考截图没有分隔线"
    src = (ROOT / "rewards_assistant" / "ui" /
           "account_page.py").read_text("utf-8")
    assert "QInputDialog" not in src and "QDialog" not in src
    assert "_RadioDot" not in src
    assert "QMessageBox" in src, "只有删除确认仍用对话框"
    page.deleteLater()


# ---------------------------------------------------------------- 内联管理

def test_manage_edits_in_current_page_without_dialogs(qapp, monkeypatch):
    from rewards_assistant.ui.account_page import AccountPage

    made = instances.create_instance("旧名字", "zh")
    ident = str(made["id"])
    page = _page()
    page._select(ident)

    def forbidden(*_a, **_k):
        raise AssertionError("管理账户不应弹出新窗口")

    monkeypatch.setattr("rewards_assistant.ui.account_page.QMessageBox.warning",
                        forbidden)
    card = next(c for c in page._cards if c.ident == ident)
    manage = next(b for b in card.findChildren(__import__(
        "PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)
        if b.property("kind") == "manage")
    page._select("default")                    # 选中另一个账号也不影响卡片操作
    manage.click()
    assert not page.editor.isHidden() and page.editor.mode == "manage"
    assert page._edit_ident == ident
    assert page.cards_lay.itemAt(page.cards_lay.indexOf(card) + 1).widget() \
        is page.editor, "编辑区就在这张卡片下方"
    assert page.editor.name_edit.text() == "旧名字"
    assert page.add_btn.isHidden()

    page.editor.name_edit.setText("新名字")
    page.editor.choose_look(3)
    page.editor.ok_btn.click()
    assert page.editor.isHidden() and not page.add_btn.isHidden()
    assert config.instance_label(ident) == "新名字"
    assert next(e for e in instances.list_instances()
                if str(e["id"]) == ident)["icon"] == "heart"
    assert any("新名字" in w.text() for c in page._cards
               for w in c.findChildren(__import__(
                   "PySide6.QtWidgets", fromlist=["QLabel"]).QLabel))
    assert "账户资料已更新" in page.status.text()
    assert isinstance(page, AccountPage)
    page.deleteLater()


def test_inline_editor_cancel_restores_add_entry(qapp):
    page = _page()
    page.add_btn.click()
    page.editor.cancel_btn.click()
    assert page.editor.isHidden() and not page.add_btn.isHidden()
    assert page.status.text() == ""
    page.deleteLater()


# ---------------------------------------------------------------- 卡片视觉风格

def test_account_page_uses_flat_card_style(qapp):
    """扁平返回键 / 单一细边卡片 / 淡蓝淡红操作键，全页无投影、无左边框叠加。"""
    instances.create_instance("附加账户", "zh")
    page = _page()
    # 返回键与积分日历左侧翻页键同款：符号、30×26、calNavBtn 样式
    assert page.back_btn.text() == "‹"
    assert page.back_btn.objectName() == "calNavBtn"
    assert (page.back_btn.width(), page.back_btn.height()) == (30, 26)
    assert page.back_btn.property("hero") is None
    assert page.back_btn.graphicsEffect() is None, "返回键不再有投影"

    assert page.cards_lay.spacing() >= 12, "卡片之间留白更大"
    card = page._cards[0]
    assert card.layout().spacing() >= 10
    assert card.layout().contentsMargins().left() >= 12
    assert "border-radius: 14px" in card.styleSheet()
    sel = [c for c in page._cards if c.ident == page._selected][0]
    style = sel.styleSheet()
    assert "1px solid" in style and "background:" in style
    assert "border-left" not in style, "左侧不再叠一条边框线"
    assert style.count("border:") == 1, "选中态只有一圈边框"
    assert sel.graphicsEffect() is None
    # 反复选中不应产生 / 堆积任何图形特效
    sel.set_selected(True)
    assert sel.graphicsEffect() is None
    others = [c for c in page._cards if c is not sel]
    assert others and all(c.graphicsEffect() is None for c in others)

    css = __import__("rewards_assistant.ui.theme", fromlist=["x"]).stylesheet()
    assert "QPushButton#acctCardBtn[kind=\"delete\"]" in css
    assert "rgba(" in css and 'hero="true"' not in css
    assert "qlineargradient" not in css, "扁平化后不再有渐变"
    assert "QPushButton#acctOpen" in css, "两键共用同一套样式"
    assert "QFrame#acctFooter" not in css, "不再有固定底部操作区"
    assert "border-radius: 12px" in css
    page.deleteLater()


# ---------------------------------------------------------------- 新建后等待进入

def test_new_account_waits_for_enter_before_launch(qapp, monkeypatch):
    """新建只落盘并选中；点「进入账户」才由 enter_account 拉起独立进程。"""
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings(), store=Store())
    win.show_accounts()
    page = win.account_page
    launched = []
    monkeypatch.setattr(instances, "launch_instance",
                        lambda ident, **kw: launched.append((ident, kw)) or True)

    page.add_btn.click()
    page.editor.name_edit.setText("新账号")
    page.editor.ok_btn.click()
    ident = next(str(e["id"]) for e in instances.list_instances()
                 if str(e["label"]) == "新账号")
    assert launched == [], "新建后不能主动打开页面"
    assert page._selected == ident, "新账号建好即选中"
    assert "账户已创建" in page.status.text()
    assert any(c.ident == ident for c in page._cards)

    page.enter_btn.click()
    assert launched == [(ident, {"enter": True})], "点击进入才打开对应账号"
    win.close()
    win.deleteLater()


# ---------------------------------------------------------------- 返回来源

def test_back_from_home_source_returns_home(qapp):
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings(), store=Store())
    win.show_home()
    win.show_accounts()
    win.account_page.back_btn.click()
    assert win.stack.currentWidget() is win.home
    win.close()
    win.deleteLater()
