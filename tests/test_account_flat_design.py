# -*- coding: utf-8 -*-
"""账户切换页扁平化重设计：语言由设置页统一控制、无阴影、元素依次出现。

覆盖：
* 账号页不提供任何语言切换按键，只读 window.lang 套用中英文文案；
* 设置页 ui_language 是唯一语言入口，切换后重建整栈、账号页同步换文案；
* 全页无投影 / 无渐变，卡片选中靠细边 + 左侧强调条；
* 布局收口为「顶部计数 → 卡片列表 → 扁平底部操作区 → 轻量状态行」；
* 打开账号页时 enter_widgets() 按视觉顺序交给 stagger_enter 逐项淡入。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from rewards_assistant.core import config, instances
from rewards_assistant.ui import effects, viewmodel as vm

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


def _page(lang_window=None):
    from rewards_assistant.ui.account_page import AccountPage

    page = AccountPage(lang_window)
    page.refresh()
    return page


def _card_buttons(page):
    from PySide6.QtWidgets import QPushButton
    return [[b.text() for b in card.findChildren(QPushButton)
             if b.objectName() == "acctCardBtn"] for card in page._cards]


# ---------------------------------------------------------------- 语言统一控制

def test_account_page_has_no_language_switch():
    page = _src("rewards_assistant/ui/account_page.py")
    for gone in ("Segmented", "lang_seg", "LANG_OPTIONS",
                 "_on_language_changed", 'set_pref("ui_language"',
                 "中文 / English"):
        assert gone not in page, f"账号页不应有语言切换控件：{gone}"
    assert "ACCOUNT_I18N" in page and "def _t(" in page
    assert "def set_language(" in page, "只保留被动套用文案的入口"
    assert 'getattr(window, "lang"' in page
    assert "ui_language" in page, "注释里明确语言由设置页统一控制"
    assert not hasattr(effects, "slide_in")


def test_settings_page_is_the_only_language_entry():
    win = _src("rewards_assistant/ui/main_window.py")
    assert 'self.lang_seg = Segmented(["中文", "English", "跟随系统"]' in win
    assert "resolve_language(value)" in win
    assert 'elif key == "ui_language":' in win
    assert "self.rebuild_ui()" in win
    assert vm.resolve_language("中文") == "zh"
    assert vm.resolve_language("English") == "en"


def test_language_change_from_settings_rebuilds_account_page(qapp):
    """真实链路：设置页语言 → ui_language 落盘 → 整栈重建 → 账号页英文。"""
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings(), store=Store())
    win.set_pref("ui_language", "中文")
    assert win.stack.currentWidget() is win.account_page
    assert win.account_page.back_btn.text() == "‹"

    win.set_pref("ui_language", "English")
    assert win.settings.get("ui_language") == "English"
    assert win.lang == "en"
    assert win.account_page.lang == "en"
    assert win.stack.currentWidget() is win.account_page
    assert win.account_page.back_btn.text() == "‹"
    assert win.account_page.enter_btn.text() == "Open"
    assert win.settings_page.lang_seg.value() == "English"
    assert not hasattr(win.account_page, "lang_seg")
    assert getattr(win, "_hsa_fade", None) is None, \
        "账户页走逐项淡入，不叠加整页淡入"
    win.close()


def test_chinese_default_wording_and_count(qapp):
    page = _page()
    assert page.lang == "zh"
    assert page.back_btn.text() == "‹"
    assert page.enter_btn.text() == "打开"
    from PySide6.QtWidgets import QLabel
    card_labels = [w.text() for w in page._cards[0].findChildren(QLabel)]
    assert "自动登录" in card_labels, "自动登录挪到账号图标下方"
    assert page._cards[0].auto_check.isCheckable()
    assert all(b == ["管理账户", "删除账户"] for b in _card_buttons(page))
    assert page.editor.name_edit.placeholderText() == "账户名称"
    assert page.editor.ok_btn.text() == "创建"
    assert page.count_label.text() == "共 1 个账号"
    page.deleteLater()


def test_english_copy_is_applied_from_window_language(qapp):
    """账号页只读窗口语言；英文文案、计数、确认框一起切换。"""
    page = _page(SimpleNamespace(lang="en"))
    assert page.lang == "en"
    assert page.back_btn.text() == "‹"
    assert page.enter_btn.text() == "Open"
    assert page.count_label.text() == "1 accounts"
    assert all(b == ["Manage", "Delete"] for b in _card_buttons(page))
    assert page.editor.name_edit.placeholderText() == "Account name"
    assert page.editor.cancel_btn.text() == "Cancel"
    assert page.editor.ok_btn.text() == "Create"
    from PySide6.QtWidgets import QLabel
    labels = [w.text() for w in page._cards[0].findChildren(QLabel)]
    assert "Auto login" in labels, "卡片内自动登录文案随语言切换"
    assert any("Running" in x or "Not running" in x for x in labels)
    assert any("Signed in" in x or "Signed out" in x for x in labels)
    assert any("pts" in x for x in labels)
    page._manage(page._selected)
    assert page.editor.ok_btn.text() == "Save"
    page.deleteLater()


def test_set_language_is_passive_only(qapp):
    """set_language 只套文案，不写任何设置，也不产生切换控件。"""
    calls = []
    win = SimpleNamespace(lang="zh", set_pref=lambda k, v: calls.append((k, v)))
    page = _page(win)
    page.set_language("en")
    assert calls == []
    assert not hasattr(page, "lang_seg")
    assert page.back_btn.text() == "‹"
    assert page.count_label.text() == "1 accounts"
    page.deleteLater()


def test_i18n_tables_stay_in_sync():
    from rewards_assistant.ui.account_page import ACCOUNT_I18N, _t

    assert set(ACCOUNT_I18N) == {"zh", "en"}
    assert set(ACCOUNT_I18N["zh"]) == set(ACCOUNT_I18N["en"])
    assert all(ACCOUNT_I18N["zh"][k] != ACCOUNT_I18N["en"][k]
               for k in ACCOUNT_I18N["zh"])
    assert _t("en", "points", n=1234) == "1,234 pts"
    assert _t("en", "count", n=3) == "3 accounts"
    assert _t("en", "delete_q1", label="Work").endswith("cannot be undone.")
    assert _t("zh", "not_a_key") == "not_a_key"
    assert _t("xx", "enter") == "打开"


def test_english_status_and_confirmations(qapp, monkeypatch):
    page = _page(SimpleNamespace(lang="en"))
    monkeypatch.setattr(instances, "account_summaries", lambda: [])
    page.refresh()
    assert page.status.text() == "No accounts yet. Create one first."
    captured = {"titles": [], "texts": []}
    from PySide6.QtWidgets import QMessageBox

    def ask(_parent, title, text, *_a, **_k):
        captured["titles"].append(title)
        captured["texts"].append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr("rewards_assistant.ui.account_page.QMessageBox.question", ask)
    page._delete("default")
    assert captured["titles"] == ["Delete account"]
    assert "cannot be undone" in captured["texts"][0]
    page.deleteLater()


# ---------------------------------------------------------------- 扁平化 / 布局

def test_no_shadow_or_gradient_anywhere(qapp):
    from rewards_assistant.ui import theme

    page = _src("rewards_assistant/ui/account_page.py")
    assert "QGraphicsDropShadowEffect" not in page
    assert "_card_shadow" not in page
    css = theme.stylesheet()
    assert "qlineargradient" not in css
    p = _page()
    widgets = [p.back_btn, p.count_label, *p._cards, p.add_btn,
               p.enter_btn, p.status]
    assert all(w.graphicsEffect() is None for w in widgets), \
        "扁平化页面不应有任何图形特效（动画的淡入 effect 另行登记）"
    p.deleteLater()


def test_layout_is_grouped_into_flat_sections(qapp):
    from PySide6.QtWidgets import QScrollArea

    p = _page()
    outer = p.layout()
    assert outer.count() == 3, "顶部行 / 内容区 / 状态行"
    top = outer.itemAt(0).layout()
    assert p.back_btn in [top.itemAt(i).widget() for i in range(top.count())]
    assert p.count_label in [top.itemAt(i).widget() for i in range(top.count())]
    assert p.count_label.objectName() == "tiny"
    body = outer.itemAt(1).layout()
    assert isinstance(body.itemAt(0).widget(), QScrollArea)
    assert body.count() == 1, "内容区只有滚动区，没有固定底部操作区"
    assert not hasattr(p, "footer")
    # 「+」「打开」是同一行里两个分开的按键，不在 cards_lay 的直接子项里
    assert p.enter_btn.parent() is p.cards_host
    assert p.enter_btn not in [p.cards_lay.itemAt(i).widget()
                              for i in range(p.cards_lay.count())]
    from PySide6.QtWidgets import QLabel
    assert p.enter_btn.objectName() == "acctOpen"
    assert not hasattr(p, "auto_login_sw") and not hasattr(p, "auto_label")
    # 卡片内：3 列 × 2 行网格，无分隔线
    from PySide6.QtWidgets import QGridLayout
    card = p._cards[0]
    grid = card.layout()
    assert isinstance(grid, QGridLayout)
    assert grid.rowCount() == 2 and grid.columnCount() == 3
    first = grid.itemAtPosition(0, 0).layout()
    assert first is card.first_col and first.count() == 4, \
        "首列是跨两行的等间距竖排"
    assert first.itemAt(1).widget() is card.findChildren(QLabel)[0], \
        "头像在首列第一项"
    assert grid.itemAtPosition(1, 0).layout() is first, "首列跨两行"
    assert grid.itemAtPosition(0, 1).layout() is not None, "圆点 + 昵称 + 积分在 (0,1)"
    bottom = grid.itemAtPosition(1, 1).layout()
    assert bottom is not None and bottom.itemAt(1).widget().objectName() == "acctState"
    btns = [grid.itemAtPosition(r, 2).widget() for r in (0, 1)]
    assert [b.property("kind") for b in btns] == ["manage", "delete"]
    assert not hasattr(card, "divider"), "参考截图没有分隔线"
    check = card.auto_check
    assert check.parent() is card
    assert check.width() == check.height() == 15
    assert p.status.objectName() == "tiny"
    assert outer.spacing() <= 12
    assert p.cards_lay.spacing() >= 12
    p.deleteLater()


def test_circle_check_is_really_round_gray_off_and_green_on(qapp):
    """像素级验证：四角透明（圆不是方）、未选灰色空心、选中绿底白对钩。"""
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from rewards_assistant.ui import theme

    def snap():
        QApplication.processEvents()
        return check.grab().toImage().convertToFormat(
            QImage.Format.Format_ARGB32)

    def colors(img):
        return [img.pixelColor(x, y) for y in range(img.height())
                for x in range(img.width())]

    p = _page()
    check = p._cards[0].auto_check
    assert check.objectName() == "acctCheck"
    assert check.isCheckable()
    assert check.width() == check.height() == 15
    assert check.parent() is p._cards[0]
    success = QColor(theme.current()["success"])
    gray = QColor(theme.current()["text_muted"])

    off = snap()
    assert all(off.pixelColor(x, y).alpha() == 0
               for x, y in ((0, 0), (14, 0), (0, 14), (14, 14))), \
        "四角透明：是圆形，不是方形蓝色块"
    assert off.pixelColor(7, 7).alpha() == 0, "未选中是空心圆"
    off_colors = colors(off)
    assert any(c.alpha() > 0 and abs(c.red() - gray.red()) < 40
               and abs(c.green() - gray.green()) < 40
               and abs(c.blue() - gray.blue()) < 40 for c in off_colors), \
        "未选中边框为灰色"
    assert not any(c.alpha() > 200 and c.green() > c.red() + 30
                   for c in off_colors), "未选中不出现绿色"

    check.setChecked(True)
    on = snap()
    assert all(on.pixelColor(x, y).alpha() == 0
               for x, y in ((0, 0), (14, 0), (0, 14), (14, 14))), \
        "选中态仍是圆形"
    on_colors = colors(on)
    assert any(c.alpha() > 200 and abs(c.red() - success.red()) < 25
               and abs(c.green() - success.green()) < 25
               and abs(c.blue() - success.blue()) < 25
               for c in on_colors), "选中底色为绿色"
    assert any(c.alpha() > 200 and min(c.red(), c.green(), c.blue()) > 220
               for c in on_colors), "选中态有白色矢量对钩"
    check.setChecked(False)
    assert snap().pixelColor(7, 7).alpha() == 0
    p.deleteLater()


def test_every_card_has_one_border_no_duplicate_left_line(qapp):
    p = _page()
    for card in p._cards:
        style = card.styleSheet()
        assert "border-left" not in style, "左侧不再叠第二条边框线"
        assert "border-top" not in style and "border-bottom" not in style
        assert style.count("border:") == 1, "只有一圈细边框"
    # 拖放提示也一样不再叠加左边框（只用上 / 下位置提示）
    p._show_drop_hint(0)
    assert "border-left" not in p._cards[0].styleSheet()
    p._show_drop_hint(-1)
    p.deleteLater()


def _first_column_items(card):
    """首列跨行竖排里的三项：头像 / 圆形对钩 / 自动登录文字。"""
    from PySide6.QtWidgets import QLabel

    first = card.first_col
    assert first.count() == 4 and first.itemAt(0).spacerItem() is not None, \
        "顶部 stretch 让整组贴网格底边"
    avatar = first.itemAt(1).widget()
    check = first.itemAt(2).widget()
    label = first.itemAt(3).widget()
    assert isinstance(avatar, QLabel) and avatar.pixmap() is not None
    assert check is card.auto_check
    assert isinstance(label, QLabel) and label.text() == "自动登录"
    return avatar, check, label


def test_first_column_is_centered_with_3px_equal_spacing(qapp):
    """头像 / 对钩 / 自动登录：水平居中同一中轴，纵向等间距 3px。"""
    from PySide6.QtWidgets import QApplication

    p = _page()
    p.show()
    QApplication.processEvents()
    for card in p._cards:
        avatar, check, label = _first_column_items(card)
        first = card.first_col
        assert first.spacing() == 3
        for i in (1, 2, 3):
            assert first.itemAt(i).alignment() & Qt.AlignmentFlag.AlignHCenter, \
                f"首列第 {i} 项水平居中"
        assert avatar.alignment() & Qt.AlignmentFlag.AlignHCenter
        assert label.alignment() & Qt.AlignmentFlag.AlignHCenter
        assert len({avatar.geometry().center().x(),
                    check.geometry().center().x(),
                    label.geometry().center().x()}) == 1, \
            "三元素同一中轴线"
        # QRect.bottom() 含端点，用 top+height 算空白像素才等于 spacing
        assert check.geometry().top() - (avatar.geometry().top() +
                                         avatar.geometry().height()) == 3, \
            "头像与对钩间距 3px"
        assert label.geometry().top() - (check.geometry().top() +
                                         check.geometry().height()) == 3, \
            "对钩与文字间距 3px"
        assert label.width() == 48 and check.width() == check.height() == 15
        assert label.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert not check.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents), \
            "圆形对钩必须能独立点击"
    p.deleteLater()


def test_bottom_row_shares_one_baseline(qapp):
    """自动登录 / 运行中·已登录 / 删除账号三者底边严格一致。"""
    from PySide6.QtWidgets import QApplication

    p = _page()
    p.show()
    QApplication.processEvents()
    for card in p._cards:
        grid = card.layout()
        _, _, label = _first_column_items(card)
        state = grid.itemAtPosition(1, 1).layout().itemAt(1).widget()
        delete_btn = grid.itemAtPosition(1, 2).widget()
        assert state.objectName() == "acctState"
        assert delete_btn.property("kind") == "delete"
        assert len({label.geometry().bottom(),
                    state.geometry().bottom(),
                    delete_btn.geometry().bottom()}) == 1, \
            "下排三项共用一条底边"
        assert grid.itemAtPosition(1, 1).alignment() & \
            Qt.AlignmentFlag.AlignBottom
        assert grid.itemAtPosition(1, 2).alignment() & \
            Qt.AlignmentFlag.AlignBottom
    p.deleteLater()


def test_middle_column_shares_one_left_edge(qapp):
    """运行中·已登录 / 积分 / 账户昵称三者左边界严格一致。"""
    from PySide6.QtWidgets import QApplication

    p = _page()
    p.show()
    QApplication.processEvents()
    for card in p._cards:
        grid = card.layout()
        upper = grid.itemAtPosition(0, 1).layout()
        assert upper is not None and upper.count() == 2
        assert upper.itemAt(0).widget() is card.current_dot
        info = upper.itemAt(1).layout()
        assert info is not None and info.count() == 3
        name, pts = info.itemAt(0).widget(), info.itemAt(1).widget()
        state = grid.itemAtPosition(1, 1).layout().itemAt(1).widget()
        assert name.objectName() == "acctName" and pts.objectName() == "body"
        assert state.objectName() == "acctState"
        assert len({name.geometry().left(), pts.geometry().left(),
                    state.geometry().left()}) == 1, \
            "昵称 / 积分 / 状态共用一条左边界"
        assert state.alignment() & Qt.AlignmentFlag.AlignLeft
    p.deleteLater()


def test_every_card_shares_one_uniform_grid(qapp):
    """统一布局规则：网格尺寸、列宽、按钮尺寸与位置、卡片高度逐卡一致。"""
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication, QPushButton

    p = _page()
    instances.create_instance("第三个账号", "zh", icon="heart", color="red")
    instances.create_instance("第四个账号", "zh", icon="star", color="orange")
    p.refresh()
    p.show()
    QApplication.processEvents()
    specs = []
    for card in p._cards:
        grid = card.layout()
        buttons = [grid.itemAtPosition(r, 2).widget() for r in (0, 1)]
        specs.append({
            "shape": (grid.rowCount(), grid.columnCount()),
            "margins": grid.contentsMargins().left(),
            "h_spacing": grid.horizontalSpacing(),
            "v_spacing": grid.verticalSpacing(),
            "stretch": grid.columnStretch(1),
            "row_stretch": grid.rowStretch(0),
            "stack_gap": card.first_col.spacing(),
            "avatar": _first_column_items(card)[0].size(),
            "btn": [b.size() for b in buttons],
            "height": card.height(),
            "btn_x": [b.geometry().x() for b in buttons],
            "btn_y": [b.geometry().y() for b in buttons],
        })
        assert all(isinstance(b, QPushButton) for b in buttons)
    assert len(specs) == 3  # 当前账号 + 两个新建账号
    for key in ("shape", "margins", "h_spacing", "v_spacing", "stretch",
                "row_stretch", "stack_gap", "avatar", "btn", "height",
                "btn_x", "btn_y"):
        assert len({str(s[key]) for s in specs}) == 1, f"{key} 各卡不一致"
    assert specs[0]["shape"] == (2, 3)
    assert specs[0]["margins"] == 12
    assert specs[0]["h_spacing"] == specs[0]["v_spacing"] == 10
    assert specs[0]["stretch"] == specs[0]["row_stretch"] == 1
    assert specs[0]["stack_gap"] == 3
    assert specs[0]["avatar"] == QSize(48, 48)
    assert specs[0]["btn"] == [QSize(104, 36)] * 2
    # 两个胶囊键分行，不是紧挨着的竖排
    assert specs[0]["btn_y"][1] - specs[0]["btn_y"][0] >= 36
    p.deleteLater()


def test_settings_page_has_no_auto_login_switch():
    """设置页不再有自动登录开关：账户切换页的卡片是唯一入口。"""
    win = _src("rewards_assistant/ui/main_window.py")
    assert "auto_login_sw" not in win
    assert 'tr(lang, "auto_login")' not in win
    assert "set_auto_login" not in win
    vm_src = _src("rewards_assistant/ui/viewmodel.py")
    assert '"auto_login":' not in vm_src, "i18n 表里的冗余键一并清掉"
    page = _src("rewards_assistant/ui/account_page.py")
    assert "CircleCheck" in page and "auto_login_toggled" in page


# ---------------------------------------------------------------- 依次出现

def test_enter_widgets_follow_visual_order(qapp):
    from PySide6.QtWidgets import QWidget

    p = _page()
    items = p.enter_widgets()
    assert items[:2] == [p.back_btn, p.count_label]
    assert items[2:2 + len(p._cards)] == p._cards
    assert items[-3:] == [p.add_btn, p.enter_btn, p.status]
    assert all(isinstance(w, QWidget) for w in items)
    assert len(items) == len(set(map(id, items))), "同一控件不重复淡入"
    assert [vm.stagger_delay(i) for i in range(len(items))] == \
        [i * vm.STAGGER_STEP_MS for i in range(len(items))]
    p.deleteLater()


def test_stagger_enter_registers_each_element_and_can_be_stopped(qapp):
    p = _page()
    effects.stagger_enter(p.enter_widgets())
    for w in p.enter_widgets():
        assert len(w._hsa_anims) == 1
    effects.stop_animations(p)
    assert all(w._hsa_anims == [] for w in p.enter_widgets())
    p.deleteLater()


def test_main_window_uses_stagger_for_account_page():
    win = _src("rewards_assistant/ui/main_window.py")
    assert "effects.slide_in" not in win
    assert "def _fade_after_rebuild" in win
    body = win.split("    def show_accounts(self) -> None:")[1].split(
        "    def _back_from_accounts(")[0]
    assert "effects.stagger_enter(self.account_page.enter_widgets())" in body
    rebuild = win.split("    def rebuild_ui(self) -> None:")[1].split(
        "    def show_settings(")[0]
    assert "effects.stagger_enter(self.stack.currentWidget().enter_widgets())" \
        in rebuild
    assert "if self.stack.currentWidget() is self.account_page:" in win
    eff = _src("rewards_assistant/ui/effects.py")
    assert "def slide_in" not in eff and "_hsa_slide" not in eff
    assert "def stagger_enter" in eff and "def stop_animations" in eff


def test_show_accounts_animates_every_element(qapp):
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui.main_window import ModernMainWindow

    win = ModernMainWindow(settings=Settings(), store=Store())
    win.show_home()
    win.show_accounts()
    assert win.stack.currentWidget() is win.account_page
    for w in win.account_page.enter_widgets():
        assert len(w._hsa_anims) == 1, f"{w.objectName()} 应参与逐项淡入"
    win.close()
