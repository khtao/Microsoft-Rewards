# -*- coding: utf-8 -*-
"""账户切换页：主窗口页面栈的第一屏，不再是独立登录对话框。

单页完成「选账户 / 建账户 / 改账户 / 删账户 / 拖卡片排序」，没有分页选项
卡，也不再有品牌图标、大标题和段落说明：顶部只有「返回」，紧接着就是账号
卡片列表。每张卡展示「运行中 / 未运行」与「已登录 / 未登录」两组短状态，
最右侧是带文字说明的「管理账户」「删除账户」两个竖排按键；没有单选圆点，
选中由淡蓝底、主题蓝边与外圈蓝色光晕表示；卡片可直接按住拖动重排。列表下方的「+」和卡片的管理键都在本页内联展开编辑区
（管理时插在该卡片下方），不弹新窗口；只有删除确认沿用对话框。

自动登录按账号分别写在它自己的 instance.json 里。本页只发信号，业务一律
交给 ``ModernMainWindow``：切换别的账号要另起独立进程（一个进程只绑定一个
账号），删除当前账号还要关掉本窗口。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import QMimeData, QPoint, QPointF, QSize, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QDrag, QFont, QIcon, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

DRAG_MIME = "application/x-msrewards-account"
CARD_RADIUS = 18      # 账户卡的大圆角，选中 / 拖放提示共用一份样式


def _card_style(pal: Dict[str, str], selected: bool,
                edge: str = "") -> str:
    """选中 = 淡蓝底 + 3px 主题蓝边；未选中 = 白底 + 1px 淡边。"""
    bg = pal["primary_soft"] if selected else pal["card"]
    border = pal["primary"] if selected else pal["border"]
    width = 3 if selected else 1
    return (f"QFrame#acctCard {{ background: {bg}; "
            f"border: {width}px solid {border}; "
            f"border-radius: {CARD_RADIUS}px; {edge} }}")


def _card_shadow(card: QFrame, pal: Dict[str, str], selected: bool) -> None:
    """选中卡片外圈蓝光晕、其余淡灰阴影；每卡只持有一个 effect 不累积。"""
    eff = card.graphicsEffect()
    if not isinstance(eff, QGraphicsDropShadowEffect):
        eff = QGraphicsDropShadowEffect(card)
        card.setGraphicsEffect(eff)
    eff.setBlurRadius(20 if selected else 14)
    eff.setOffset(0, 3 if selected else 2)
    color = QColor(pal["primary"] if selected else "#7e8ea8")
    color.setAlpha(120 if selected else 55)
    eff.setColor(color)

from rewards_assistant.core import instances
from rewards_assistant.core.config import instance_id
from rewards_assistant.ui import theme
from rewards_assistant.ui.widgets import Switch

# 五套固定外观：图形 + 配色，用户「更换图标」与创建账号都从这套里选。
APPEARANCES = (
    ("person", "blue", "默认头像"),
    ("briefcase", "purple", "工作"),
    ("leaf", "green", "出行"),
    ("heart", "red", "家庭"),
    ("star", "orange", "收藏"),
)
_COLOR_BG = {
    "blue": "#e8f0ff", "purple": "#f1eaff", "green": "#e6f5ec",
    "red": "#ffe9ec", "orange": "#fff1dc",
}
_COLOR_INK = {
    "blue": "#2f6bff", "purple": "#7c5cff", "green": "#2f9e5f",
    "red": "#e0454b", "orange": "#f59e0b",
}


def _draw_glyph(p: QPainter, icon: str, cx: float, cy: float,
                r: float, ink: QColor) -> None:
    """在圆底中央画白色简笔图形；全部矢量，不用 emoji / 位图素材。"""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(ink))
    if icon == "person":
        p.drawEllipse(QPointF(cx, cy - r * 0.34), r * 0.30, r * 0.30)
        path = QPainterPath()
        path.moveTo(cx - r * 0.52, cy + r * 0.62)
        path.quadTo(cx - r * 0.48, cy - r * 0.02, cx, cy - r * 0.02)
        path.quadTo(cx + r * 0.48, cy - r * 0.02, cx + r * 0.52, cy + r * 0.62)
        path.closeSubpath()
        p.drawPath(path)
    elif icon == "briefcase":
        p.drawRoundedRect(int(cx - r * 0.58), int(cy - r * 0.30),
                          int(r * 1.16), int(r * 0.86), 3, 3)
        p.setPen(QPen(ink, max(1.0, r * 0.13)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(int(cx - r * 0.22), int(cy - r * 0.56),
                  int(r * 0.44), int(r * 0.40), 0, 180 * 16)
        p.setPen(QPen(QColor("#ffffff"), max(1.0, r * 0.10)))
        p.drawLine(QPointF(cx - r * 0.58, cy + r * 0.12),
                   QPointF(cx + r * 0.58, cy + r * 0.12))
    elif icon == "leaf":
        p.save()
        p.translate(cx, cy)
        p.rotate(-38)
        p.drawEllipse(QPointF(0, 0), r * 0.60, r * 0.34)
        p.setPen(QPen(QColor("#ffffff"), max(1.0, r * 0.09)))
        p.drawLine(QPointF(-r * 0.48, r * 0.16), QPointF(r * 0.48, -r * 0.16))
        p.restore()
    elif icon == "heart":
        path = QPainterPath()
        path.moveTo(cx, cy + r * 0.55)
        path.cubicTo(cx - r * 1.25, cy - r * 0.10,
                     cx - r * 0.45, cy - r * 0.92, cx, cy - r * 0.28)
        path.cubicTo(cx + r * 0.45, cy - r * 0.92,
                     cx + r * 1.25, cy - r * 0.10, cx, cy + r * 0.55)
        p.drawPath(path)
    else:                                      # star
        path = QPainterPath()
        import math
        for i in range(10):
            rad = r * (0.72 if i % 2 == 0 else 0.31)
            a = -math.pi / 2 + i * math.pi / 5
            pt = QPointF(cx + rad * math.cos(a), cy + rad * math.sin(a))
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        p.drawPath(path)


def account_avatar(icon: str, color: str, size: int = 44,
                   pal: Optional[Dict[str, str]] = None) -> QPixmap:
    """彩色圆底 + 白色简笔图形的矢量头像。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    bg = QColor(_COLOR_BG.get(color, _COLOR_BG["blue"]))
    if (pal or theme.current()).get("window", "").startswith("#1"):
        bg = bg.darker(155)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(bg))
    p.drawEllipse(1, 1, size - 2, size - 2)
    _draw_glyph(p, icon, size / 2, size / 2, size * 0.30,
                QColor(_COLOR_INK.get(color, _COLOR_INK["blue"])))
    p.end()
    return pm


def tool_pixmap(kind: str, pal: Dict[str, str], size: int = 26) -> QPixmap:
    """底部三张工具卡的线条小图标：铅笔 / 上下箭头 / 垃圾桶。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    ink = QColor(pal["danger"] if kind == "delete" else pal["primary"])
    pen = QPen(ink, max(1.6, size * 0.075))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    u = size / 26.0
    if kind == "manage":
        p.drawLine(QPointF(5 * u, 21 * u), QPointF(19 * u, 7 * u))
        p.drawLine(QPointF(15 * u, 5 * u), QPointF(21 * u, 11 * u))
        p.drawLine(QPointF(5 * u, 21 * u), QPointF(8 * u, 24 * u))
    elif kind == "sort":
        p.drawLine(QPointF(8 * u, 4 * u), QPointF(8 * u, 22 * u))
        p.drawLine(QPointF(4 * u, 8 * u), QPointF(8 * u, 4 * u))
        p.drawLine(QPointF(8 * u, 4 * u), QPointF(12 * u, 8 * u))
        p.drawLine(QPointF(18 * u, 22 * u), QPointF(18 * u, 4 * u))
        p.drawLine(QPointF(14 * u, 18 * u), QPointF(18 * u, 22 * u))
        p.drawLine(QPointF(18 * u, 22 * u), QPointF(22 * u, 18 * u))
    else:
        p.drawLine(QPointF(4 * u, 7 * u), QPointF(22 * u, 7 * u))
        p.drawLine(QPointF(6 * u, 7 * u), QPointF(7 * u, 22 * u))
        p.drawLine(QPointF(20 * u, 7 * u), QPointF(19 * u, 22 * u))
        p.drawLine(QPointF(7 * u, 22 * u), QPointF(19 * u, 22 * u))
        p.drawLine(QPointF(10 * u, 4 * u), QPointF(16 * u, 4 * u))
        p.drawLine(QPointF(11 * u, 11 * u), QPointF(11 * u, 18 * u))
        p.drawLine(QPointF(15 * u, 11 * u), QPointF(15 * u, 18 * u))
    p.end()
    return pm


class AccountCard(QFrame):
    """一行账号：头像 / 昵称 / 积分 / 两组状态 + 最右侧管理 / 删除键。

    没有单选圆点：选中态是淡蓝底 + 3px 主题蓝边 + 外圈蓝色光晕。最右侧竖排带文字的
    按键「管理账户」「删除账户」，操作对象就是这张卡自己的账号。
    状态只有「运行中 / 未运行」和「已登录 / 未登录」两种短文案，来源都是
    ``instances.account_status()`` 的本地只读判据，不联网、不解密凭证。
    按住卡片拖动即可重排：按下仍照常选中，移动超过阈值才启动 QDrag。
    """

    clicked = Signal(str)
    manage_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, entry: dict, pal: Dict[str, str], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("acctCard")
        self.ident = str(entry["id"])
        self._selected = False
        self._press_pos: Optional[QPoint] = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 14, 12, 14)
        lay.setSpacing(10)

        avatar = QLabel()
        avatar.setFixedSize(48, 48)
        avatar.setPixmap(account_avatar(str(entry["icon"]),
                                        str(entry["color"]), 48, pal))
        lay.addWidget(avatar)

        col = QVBoxLayout()
        col.setSpacing(3)
        label = str(entry["label"])
        if entry.get("is_preferred_default") and "默认" not in label:
            label += "  · 默认"
        name = QLabel(label)
        name.setObjectName("acctName")
        f = QFont(name.font())
        f.setPointSize(13)
        f.setBold(True)
        name.setFont(f)
        col.addWidget(name)
        av, today = entry.get("available"), entry.get("today")
        av_txt = f"{int(av):,} 积分" if isinstance(av, int) else "-- 积分"
        td_txt = f"今日 {int(today):,} 积分" if isinstance(today, int) else "今日 -- 积分"
        pts = QLabel(f"{av_txt} · {td_txt}")
        pts.setObjectName("body")
        pts.setStyleSheet(f"font-size: 12px; color: {pal['text_sub']};")
        col.addWidget(pts)
        run_txt = "运行中" if entry.get("running") else "未运行"
        login_txt = "已登录" if entry.get("logged_in") else "未登录"
        state = QLabel(f"{run_txt}  ·  {login_txt}")
        state.setObjectName("acctState")
        ink = theme.current()["success"] if entry.get("running") else pal["text_muted"]
        state.setStyleSheet(f"color: {ink}; font-size: 12px;")
        col.addWidget(state)
        lay.addLayout(col, 1)

        # 最右侧竖排两个带文字说明的按键，图标 + 四字说明一眼能对上功能，
        # 操作对象由信号直接带这张卡自己的账号 id。
        actions = QVBoxLayout()
        actions.setSpacing(6)
        for kind, text, slot in (("manage", "管理账户", self.manage_requested),
                                  ("delete", "删除账户", self.delete_requested)):
            b = QPushButton(text)
            b.setObjectName("acctCardBtn")
            b.setProperty("kind", kind)
            b.setIcon(QIcon(tool_pixmap(kind, pal, 18)))
            b.setIconSize(QSize(18, 18))
            b.setFixedWidth(96)
            b.setFixedHeight(32)
            b.clicked.connect(lambda _c=False, s=slot: s.emit(self.ident))
            actions.addWidget(b)
        lay.addLayout(actions)

        # 头像 / 昵称 / 积分 / 状态都是子控件，默认会吞掉鼠标按下事件，
        # 用户点这些最显眼的位置反而选不中账号。让非按钮子控件穿透到整张
        # 卡片，任意位置都能选中；右侧两个 QPushButton 是例外，必须能点。
        for child in self.findChildren(QWidget):
            if not isinstance(child, QPushButton):
                child.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_selected(self, on: bool) -> None:
        self._selected = bool(on)
        pal = theme.current()
        self.setStyleSheet(_card_style(pal, self._selected))
        _card_shadow(self, pal, self._selected)

    def mousePressEvent(self, event) -> None:
        self._press_pos = event.position().toPoint()
        self.clicked.emit(self.ident)

    def mouseMoveEvent(self, event) -> None:
        """左键拖过 10px 才起拖，普通点击 / 轻碰不会误触发。"""
        if (self._press_pos is None
                or not event.buttons() & Qt.MouseButton.LeftButton
                or (event.position().toPoint() - self._press_pos).manhattanLength() < 10):
            return
        self._press_pos = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(DRAG_MIME, self.ident.encode("utf-8"))
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.setHotSpot(event.position().toPoint() - self.rect().topLeft())
        drag.exec(Qt.DropAction.MoveAction)


class AccountListHost(QWidget):
    """卡片列表的放置区：接受卡片拖放，按落点算出插入下标交给页面。"""

    def __init__(self, page, parent=None) -> None:
        super().__init__(parent)
        self.page = page
        self.setAcceptDrops(True)

    def _accept(self, event) -> bool:
        return DRAG_MIME in event.mimeData().formats()

    def _index_at(self, y: int) -> int:
        """落点在哪张卡的上半部分，就插到它前面；否则插到末尾。"""
        cards = self.page._cards
        for i, card in enumerate(cards):
            if y < card.geometry().center().y():
                return i
        return len(cards)

    def dragEnterEvent(self, event) -> None:
        if self._accept(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if not self._accept(event):
            return
        event.acceptProposedAction()
        self.page._show_drop_hint(self._index_at(event.position().toPoint().y()))

    def dragLeaveEvent(self, _event) -> None:
        self.page._show_drop_hint(-1)

    def dropEvent(self, event) -> None:
        if not self._accept(event):
            return
        ident = bytes(event.mimeData().data(DRAG_MIME)).decode("utf-8")
        index = self._index_at(event.position().toPoint().y())
        event.acceptProposedAction()
        self.page._show_drop_hint(-1)
        if instances.move_account_to(ident, index):
            self.page.refresh()
            self.page.set_status("已调整账户顺序")


class InlineAccountEditor(QWidget):
    """本页内联编辑区：名称 + 头像 + 确定 / 取消，不弹任何新窗口。

    创建与卡片里的管理键共用同一块区域，用 ``mode`` 区分提交动作。
    """

    def __init__(self, pal: Dict[str, str], on_ok, on_cancel, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("acctEditor")
        self.mode = "create"
        self._choice_index = 0
        self._look_buttons: List[QToolButton] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 6, 2, 2)
        lay.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("body")
        self.name_edit.setPlaceholderText("账户名称")
        lay.addWidget(self.name_edit)

        looks = QHBoxLayout()
        looks.setSpacing(7)
        for i, (icon, color, _label) in enumerate(APPEARANCES):
            b = QToolButton()
            b.setObjectName("acctLook")
            b.setCheckable(True)
            b.setIcon(QIcon(account_avatar(icon, color, 40, pal)))
            b.setIconSize(QSize(40, 40))
            b.setFixedSize(50, 50)
            b.clicked.connect(lambda _c=False, n=i: self.choose_look(n))
            self._look_buttons.append(b)
            looks.addWidget(b)
        looks.addStretch(1)
        lay.addLayout(looks)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("acctBack")
        self.cancel_btn.clicked.connect(on_cancel)
        row.addWidget(self.cancel_btn, 1)
        self.ok_btn = QPushButton("创建")
        self.ok_btn.setObjectName("primary")
        self.ok_btn.clicked.connect(on_ok)
        row.addWidget(self.ok_btn, 1)
        lay.addLayout(row)
        self.choose_look(0)
        self.hide()

    def choose_look(self, index: int) -> None:
        self._choice_index = index
        for i, b in enumerate(self._look_buttons):
            b.setChecked(i == index)

    def appearance(self) -> tuple[str, str]:
        icon, color, _label = APPEARANCES[self._choice_index]
        return icon, color

    def open_for(self, mode: str, name: str = "",
                 icon: str = "", color: str = "") -> None:
        self.mode = mode
        self.name_edit.setText(name)
        self.ok_btn.setText("创建" if mode == "create" else "保存")
        idx = next((i for i, (ic, col, _) in enumerate(APPEARANCES)
                    if ic == icon and col == color), 0)
        self.choose_look(idx)
        self.show()
        self.name_edit.setFocus()

    def refresh_icons(self, pal: Dict[str, str]) -> None:
        for i, b in enumerate(self._look_buttons):
            icon, color, _ = APPEARANCES[i]
            b.setIcon(QIcon(account_avatar(icon, color, 40, pal)))


class AccountPage(QWidget):
    """账户切换：主窗口页面栈第一屏，单页完成选择与新建。"""

    account_entered = Signal(str)
    account_created = Signal(str)
    account_delete_requested = Signal(str)
    back_requested = Signal()

    def __init__(self, window=None, parent=None) -> None:
        super().__init__(parent)
        self.window = window
        self._pal = theme.current()
        self._selected: Optional[str] = None
        self._cards: List[AccountCard] = []
        self._drop_hint = -1
        self._edit_ident: Optional[str] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 16)
        outer.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.back_btn = QPushButton("←  返回")
        self.back_btn.setObjectName("acctBack")
        self.back_btn.setProperty("hero", "true")
        self.back_btn.setFixedWidth(104)
        self.back_btn.setFixedHeight(44)
        back_shadow = QGraphicsDropShadowEffect(self.back_btn)
        back_shadow.setBlurRadius(16)
        back_shadow.setOffset(0, 3)
        back_shadow.setColor(QColor(90, 105, 130, 70))
        self.back_btn.setGraphicsEffect(back_shadow)
        self.back_btn.clicked.connect(self.back_requested.emit)
        top.addWidget(self.back_btn)
        top.addStretch(1)
        outer.addLayout(top)

        # 返回键下面紧接着就是账号列表：不再有品牌图标、大标题与段落说明。
        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.cards_host = AccountListHost(self)
        self.cards_lay = QVBoxLayout(self.cards_host)
        self.cards_lay.setContentsMargins(0, 0, 0, 0)
        self.cards_lay.setSpacing(14)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroller.setWidget(self.cards_host)
        scroller.viewport().setAcceptDrops(True)
        scroller.setMinimumHeight(150)
        lay.addWidget(scroller, 1)

        self.editor = InlineAccountEditor(
            self._pal, self._on_editor_ok, self._on_editor_cancel)
        # 放在卡片列表内部、紧跟「+」：展开时编辑区就在刚才点加号的位置，
        # 不会被滚动区域的拉伸推到页面底部。refresh() 会跳过并重新挂它。
        self.cards_lay.addWidget(self.editor)

        auto_row = QHBoxLayout()
        auto_row.setSpacing(8)
        auto_label = QLabel("自动登录")
        auto_label.setObjectName("body")
        auto_row.addWidget(auto_label)
        auto_row.addStretch(1)
        self.auto_login_sw = Switch(False)
        self.auto_login_sw.toggled.connect(self._on_auto_login_toggled)
        auto_row.addWidget(self.auto_login_sw)
        lay.addLayout(auto_row)

        self.enter_btn = QPushButton("进入账户  ▶")
        self.enter_btn.setObjectName("primary")
        self.enter_btn.clicked.connect(self._on_enter)
        lay.addWidget(self.enter_btn)

        # 管理 / 删除已经融进每张卡片最右侧，不再有底部工具卡。
        outer.addLayout(lay, 1)

        self.status = QLabel("")
        self.status.setObjectName("body")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self.status)

    # ------------------------------------------------------------ 数据
    def refresh(self) -> None:
        """重建卡片列表；不持有旧控件引用，切主题重建也不会访问已删对象。"""
        self._pal = theme.current()
        while self.cards_lay.count():
            item = self.cards_lay.takeAt(0)
            w = item.widget()
            if w is self.editor:
                w.setParent(None)             # 保留编辑区，稍后重新挂到加号后
                continue
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._cards = []
        self._drop_hint = -1
        entries = instances.account_summaries()
        ids = [str(e["id"]) for e in entries]
        if self._selected not in ids:
            # 本窗口绑定的账号优先；启动默认账号只是「下次点图标」的偏好，
            # 不该在账户选择页里享有默认选中的特权。
            cur = instance_id()
            self._selected = (cur if cur in ids else
                              next((str(e["id"]) for e in entries
                                    if e.get("is_preferred_default")),
                                   ids[0] if ids else None))
        for e in entries:
            card = AccountCard(e, self._pal)
            card.clicked.connect(self._select)
            card.manage_requested.connect(self._manage)
            card.delete_requested.connect(self._delete)
            self.cards_lay.addWidget(card)
            self._cards.append(card)
        # 「+」紧跟在已有账户下面，代替原来的「创建账户」分页。
        self.add_btn = QPushButton("+")
        self.add_btn.setObjectName("acctAdd")
        self.add_btn.setFixedHeight(44)
        self.add_btn.clicked.connect(self._on_add_clicked)
        self.cards_lay.addWidget(self.add_btn)
        self._attach_editor()
        self.cards_lay.addStretch(1)
        self._sync_selection()
        self._sync_auto_login()
        self.enter_btn.setEnabled(bool(entries))
        if not entries:
            self.status.setText("还没有账户，请先创建")

    def _sync_selection(self) -> None:
        for c in self._cards:
            c.set_selected(c.ident == self._selected)

    def _show_drop_hint(self, index: int) -> None:
        """拖动中在插入位置画一条主题蓝边；-1 表示清除提示。"""
        if index == self._drop_hint:
            return
        self._drop_hint = index
        pal = theme.current()
        for i, card in enumerate(self._cards):
            card.set_selected(card.ident == self._selected)
            if index < 0:
                continue
            edge = ""
            if i == index:
                edge = f"border-top: 3px solid {pal['primary']};"
            elif index == len(self._cards) and i == len(self._cards) - 1:
                edge = f"border-bottom: 3px solid {pal['primary']};"
            if edge:
                card.setStyleSheet(_card_style(
                    pal, card.ident == self._selected, edge))

    def _sync_auto_login(self) -> None:
        """开关跟着当前选中的账号走；回填时阻断信号，避免误写别的账号。"""
        enabled = bool(self._selected)
        on = enabled and instances.auto_login_enabled(self._selected)
        self.auto_login_sw.blockSignals(True)
        self.auto_login_sw.setChecked(on)
        self.auto_login_sw.setEnabled(enabled)
        self.auto_login_sw.blockSignals(False)

    def _on_auto_login_toggled(self, on: bool) -> None:
        if self._selected:
            instances.set_auto_login(self._selected, bool(on))

    def _select(self, ident: str) -> None:
        self._selected = ident
        self._sync_selection()
        self._sync_auto_login()
        self.status.setText("")

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def enter_widgets(self) -> list:
        """与主页 / 设置页共用入场动画接口；账户页不叠加动画。"""
        return []

    # ------------------------------------------------------------ 动作
    def _on_enter(self) -> None:
        if self._selected:
            self.account_entered.emit(self._selected)

    def _attach_editor(self, after: Optional[AccountCard] = None) -> None:
        """默认挂在「+」后面；管理某张卡片时移到那张卡的正下方。"""
        idx = self.cards_lay.indexOf(self.editor)
        if idx >= 0:
            self.cards_lay.takeAt(idx)
            self.editor.setParent(None)
        anchor = after if after is not None else self.add_btn
        pos = self.cards_lay.indexOf(anchor)
        self.cards_lay.insertWidget(pos + 1 if pos >= 0 else
                                    self.cards_lay.count(), self.editor)

    def _close_editor(self) -> None:
        self.editor.hide()
        self.add_btn.show()
        self._edit_ident = None

    def _on_editor_cancel(self) -> None:
        self._close_editor()
        self.status.setText("")

    def _on_editor_ok(self) -> None:
        name = self.editor.name_edit.text()
        icon, color = self.editor.appearance()
        if self.editor.mode == "create":
            self._create_account(name, icon, color)
            return
        ident = self._edit_ident
        if not ident:
            self._close_editor()
            return
        if name.strip():
            instances.rename_instance(ident, name)
        instances.set_account_appearance(ident, icon, color)
        self._close_editor()
        self.refresh()
        self.status.setText("账户资料已更新")

    def _on_add_clicked(self) -> None:
        """「+」在本页列表下方展开编辑区，不弹新窗口、不切页面。"""
        self._attach_editor()
        self.add_btn.hide()
        self.editor.open_for("create")
        self.status.setText("")

    def _create_account(self, label: str, icon: str = "", color: str = "") -> None:
        """建完只把新账号选中，不另起进程；等用户点「进入账户」再打开。"""
        try:
            entry = instances.create_instance(label, icon=icon, color=color)
        except (RuntimeError, OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        ident = str(entry["id"])
        self._selected = ident
        self._close_editor()
        self.account_created.emit(ident)
        self.refresh()
        self.status.setText("账户已创建，点「进入账户」打开")

    def _manage(self, ident: str) -> None:
        """改名 / 换头像就在该卡片下方内联完成，操作它自己而非当前选中项。"""
        entries = {str(e["id"]): e for e in instances.list_instances()}
        cur = entries.get(ident)
        if cur is None:
            return
        self._edit_ident = ident
        card = next((c for c in self._cards if c.ident == ident), None)
        self._attach_editor(card)
        self.add_btn.hide()
        self.editor.open_for("manage", str(cur["label"]),
                             str(cur["icon"]), str(cur["color"]))
        self.status.setText("")

    def _delete(self, ident: str) -> None:
        if ident != instance_id() and instances.instance_running(ident):
            self.status.setText("该账户正在运行，请先关闭它的窗口")
            return
        entries = {str(e["id"]): e for e in instances.list_instances()}
        label = str((entries.get(ident) or {}).get("label") or ident)
        buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        if QMessageBox.question(
                self, "删除账户",
                f"将删除「{label}」的积分、设置与登录状态，不可恢复。继续？",
                buttons, QMessageBox.StandardButton.No) != \
                QMessageBox.StandardButton.Yes:
            return
        if QMessageBox.question(
                self, "删除账户", "最后确认：立即清除该账户的全部本机数据？",
                buttons, QMessageBox.StandardButton.No) != \
                QMessageBox.StandardButton.Yes:
            self.status.setText("已取消删除账户")
            return
        self.account_delete_requested.emit(ident)
        self.refresh()

    # ------------------------------------------------------------ 主题
    def apply_theme(self) -> None:
        self._pal = theme.current()
        self.editor.refresh_icons(self._pal)
        self.refresh()
