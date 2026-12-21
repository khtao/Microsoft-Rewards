# -*- coding: utf-8 -*-
"""设置页去掉运行环境卡 + 账户设置键位置 + 当前账号呼吸标识 + 返回键同款。

覆盖：
* 06 运行环境卡整块删除，账户设置键位于关于卡下、导出日志上方；
* 设置页与账户页返回键和「积分日历」左侧翻页键完全同款（符号 / 尺寸 /
  objectName / 无投影 / 无 hero），且不受语言切换影响；
* 账户卡片里只有当前账号昵称变绿、昵称前有呼吸圆点，其它账号保持原色；
* 新增圆点占位后，中列昵称 / 积分 / 状态的左边界与逐卡几何仍严格一致。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from rewards_assistant.core import config, instances
from rewards_assistant.ui import theme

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


def _page(window=None):
    from rewards_assistant.ui.account_page import AccountPage

    page = AccountPage(window)
    page.refresh()
    return page


# ---------------------------------------------------------------- 运行环境卡

def test_environment_card_is_gone_from_settings_page():
    win = _src("rewards_assistant/ui/main_window.py")
    assert 'Card(number="' in win
    assert win.count('Card(number="') == 6
    assert 'Card(number="07"' not in win
    for gone in ('tr(lang, "instance_title")', "env_rows", "def refresh_instances",
                 "envBtn", "QFrame#acctDivider"):
        assert gone not in win, gone
    seg = win[win.index("class SettingsPage(QWidget):"):
              win.index("class _AccountFacade:")]
    assert seg.index("lay.addWidget(about)") < seg.index(
        "self.account_settings_btn = QPushButton") < seg.index(
        'b1 = QPushButton(tr(lang, "export_logs")'), \
        "账户设置键在关于卡下、导出日志上方"


def test_account_settings_button_between_about_and_export(qapp):
    from PySide6.QtWidgets import QVBoxLayout

    win = _window()
    page = win.settings_page
    assert not hasattr(page, "env_rows")
    lay = page.layout().itemAt(0).widget().widget().layout()
    assert isinstance(lay, QVBoxLayout)
    children = [lay.itemAt(i).widget() for i in range(lay.count())]
    i_btn = children.index(page.account_settings_btn)
    assert i_btn > 0
    about = lay.itemAt(i_btn - 1).widget()
    assert about is not None and page.about_version in \
        about.findChildren(type(page.about_version)), "前一张卡是 06 关于"
    tools = lay.itemAt(i_btn + 1).layout()
    texts = [tools.itemAt(i).widget().text() for i in range(tools.count())
             if tools.itemAt(i).widget() is not None]
    assert "导出日志" in texts
    page.account_settings_btn.click()
    assert win.stack.currentWidget() is win.account_page
    win.close()


# ---------------------------------------------------------------- 返回键同款

def test_both_back_buttons_match_calendar_prev_button(qapp):
    from rewards_assistant.ui.widgets import CalendarNav

    nav = CalendarNav()
    ref = nav.prev_btn
    assert (ref.text(), ref.objectName(), ref.width(), ref.height()) == \
        ("‹", "calNavBtn", 30, 26)

    win = _window()
    # 设置页顶部行的第一个控件就是返回键
    outer = win.settings_page.layout()
    scroll = outer.itemAt(0).widget()
    content_lay = scroll.widget().layout()
    top = content_lay.itemAt(0).layout()
    settings_back = top.itemAt(0).widget()
    account_back = win.account_page.back_btn
    for back in (settings_back, account_back):
        assert (back.text(), back.objectName(), back.width(), back.height()) == \
            (ref.text(), ref.objectName(), ref.width(), ref.height())
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        assert not isinstance(back.graphicsEffect(),
                              QGraphicsDropShadowEffect), \
            "与翻页键一样无投影（入场淡入的透明度 effect 不算）"
        assert back.property("hero") is None
    css = theme.stylesheet()
    assert "QPushButton#calNavBtn {" in css
    assert 'QPushButton#acctBack[hero="true"]' not in css
    win.close()


def test_back_button_is_symbol_only_in_both_languages(qapp):
    page = _page()
    assert page.back_btn.text() == "‹"
    page.set_language("en")
    assert page.back_btn.text() == "‹"
    assert page.enter_btn.text() == "Open"
    assert "back" not in __import__(
        "rewards_assistant.ui.account_page", fromlist=["x"]).ACCOUNT_I18N["zh"]
    page.deleteLater()


# ---------------------------------------------------------------- 当前账号标识

def test_only_current_account_has_green_name_and_breathing_dot(qapp):
    from PySide6.QtWidgets import QLabel

    instances.create_instance("附加账户", "zh", icon="leaf", color="green")
    page = _page()
    page.show()
    qapp.processEvents()
    assert len(page._cards) == 2
    success = theme.current()["success"]
    by_ident = {c.ident: c for c in page._cards}
    cur = by_ident["default"]
    other = next(c for c in page._cards if c is not cur)

    assert cur.current_dot.is_active() is True
    assert other.current_dot.is_active() is False
    assert cur.current_dot.objectName() == "acctCurrentDot"
    assert (cur.current_dot.width(), cur.current_dot.height()) == (10, 22)
    cur_name = next(w for w in cur.findChildren(QLabel)
                    if w.objectName() == "acctName")
    other_name = next(w for w in other.findChildren(QLabel)
                      if w.objectName() == "acctName")
    assert success in cur_name.styleSheet(), "当前账号昵称变绿"
    assert not other_name.styleSheet(), "非当前账号昵称保持默认颜色"

    # 呼吸：当前账号的定时器只在可见时跳动，alpha 随 tick 变化
    assert cur.current_dot._timer.isActive()
    assert not other.current_dot._timer.isActive()
    before = cur.current_dot._alpha
    for _ in range(7):
        cur.current_dot._tick()
    assert cur.current_dot._alpha != before
    assert 0.45 <= cur.current_dot._alpha <= 1.0
    cur.current_dot.hide()
    qapp.processEvents()
    assert not cur.current_dot._timer.isActive()
    page.deleteLater()


def test_dot_reservation_keeps_left_alignment_and_uniform_geometry(qapp):
    """圆点占位不破坏：中列三项共左边界、下排三项共底边、逐卡几何一致。"""
    instances.create_instance("附加账户", "zh", icon="heart", color="red")
    page = _page()
    page.show()
    qapp.processEvents()
    specs = []
    for card in page._cards:
        grid = card.layout()
        upper = grid.itemAtPosition(0, 1).layout()
        info = upper.itemAt(1).layout()
        name, pts = info.itemAt(0).widget(), info.itemAt(1).widget()
        bottom = grid.itemAtPosition(1, 1).layout()
        state = bottom.itemAt(1).widget()
        assert upper.itemAt(0).widget() is card.current_dot
        assert bottom.itemAt(0).widget().width() == 16, "下排同宽占位"
        assert len({name.geometry().left(), pts.geometry().left(),
                    state.geometry().left()}) == 1
        label = card.auto_label
        delete_btn = grid.itemAtPosition(1, 2).widget()
        assert len({label.geometry().bottom(), state.geometry().bottom(),
                    delete_btn.geometry().bottom()}) == 1
        assert state.alignment() & Qt.AlignmentFlag.AlignLeft
        specs.append((card.height(), card.current_dot.geometry().getRect(),
                      name.geometry().left()))
    assert len({s[0] for s in specs}) == 1
    assert len({s[1] for s in specs}) == 1
    assert len({s[2] for s in specs}) == 1
    page.deleteLater()


# ---------------------------------------------------------------- 本轮三项

def test_account_settings_button_shares_export_button_style(qapp):
    """账户设置键与下方「导出日志」键同款：通用 QPushButton，无专用样式。"""
    from PySide6.QtWidgets import QVBoxLayout

    win = _window()
    page = win.settings_page
    lay = page.layout().itemAt(0).widget().widget().layout()
    assert isinstance(lay, QVBoxLayout)
    i_btn = [lay.itemAt(i).widget() for i in range(lay.count())].index(
        page.account_settings_btn)
    tools = lay.itemAt(i_btn + 1).layout()
    export = next(tools.itemAt(i).widget() for i in range(tools.count())
                  if tools.itemAt(i).widget() is not None
                  and tools.itemAt(i).widget().text() == "导出日志")
    a, b = page.account_settings_btn, export
    assert a.objectName() == b.objectName() == "", "都不挂专用 objectName"
    assert a.styleSheet() == b.styleSheet()
    assert a.font().pointSize() == b.font().pointSize()
    assert a.isFlat() == b.isFlat()
    assert a.property("hero") is None and b.property("hero") is None
    src = _src("rewards_assistant/ui/main_window.py")
    assert "self.account_settings_btn.setObjectName" not in src
    win.close()


def test_open_button_is_plain_text_without_any_icon(qapp):
    """「打开」键只有两个汉字，无图标 / 箭头；英文态是 Open。"""
    from rewards_assistant.ui.account_page import ACCOUNT_I18N

    assert ACCOUNT_I18N["zh"]["enter"] == "打开"
    assert ACCOUNT_I18N["en"]["enter"] == "Open"
    assert not any(ch in ACCOUNT_I18N["zh"]["enter"]
                   for ch in ("▶", "→", "►", "»"))
    page = _page()
    btn = page.enter_btn
    assert btn.text() == "打开"
    assert btn.icon().isNull(), "不设置任何 QIcon"
    assert btn.iconSize().isEmpty() or btn.icon().isNull()
    page.set_language("en")
    assert btn.text() == "Open" and btn.icon().isNull()
    src = _src("rewards_assistant/ui/account_page.py")
    assert "self.enter_btn.setIcon" not in src
    page.deleteLater()


def test_version_is_2_6_7_across_packaging():
    """版本号单一真源：源码常量、spec、Inno、校验脚本、构建默认值全一致。"""
    from rewards_assistant.core.config import APP_VERSION

    assert APP_VERSION == "2.6.7"
    assert "APP_VERSION = '2.6.7'" in _src("MSRewardsAssistant.spec")
    assert '#define MyAppVersion "2.6.7"' in _src("installer/setup.iss")
    assert '#define MyOutputBaseFilename "MSRewardsAssistant_2.6.7_x64_Setup"' \
        in _src("installer/setup.iss")
    assert "$VersionExpected = '2.6.7'" in _src("installer/verify_setup.ps1")
    assert 'set "VER=2.6.7"' in _src("installer/build_inno.bat")
    assert "MSRewardsAssistant_2.6.7_x64_Setup.exe" in _src(
        "installer/build_inno.bat")
    assert "2.6.6" not in _src("rewards_assistant/core/config.py")
