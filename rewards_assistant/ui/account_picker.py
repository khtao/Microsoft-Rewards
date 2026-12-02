# -*- coding: utf-8 -*-
"""启动登录页：QQ 风格账号选择，上方复用现有登录流程动画。

* 账号按 ``<数据根>/<id>/`` 全独立列出，选中即进入主界面（**不做同步**，
  同步成功与否从来不是进入主界面的条件）；
* 右侧「+」新建账号，创建完成直接进主界面，不再要求二次登录；
* 「自动登录」按账号独立保存；多个账号勾了自动登录时，启动器会为每一个
  各拉起一个进程，多个主界面同时打开；
* 浏览器会话登录（本人输账号 / MFA）仍是 :mod:`ui.login_dialog` 的职责，
  主界面「未登录」时可从那里补登，不在本页代填任何凭证。
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from .. import instances
from .login_guide import LoginGuideWidget, guide_palette

_AVATAR_COLORS = (
    ("#FDEBDD", "#3E4A5B", "#8ECDF0"),
    ("#F7E3E8", "#4A3B45", "#F0B7A4"),
    ("#E7F1E3", "#3C4A3B", "#A9D5A0"),
    ("#EDE9F7", "#453E5C", "#BFB0EA"),
)


def _avatar_pixmap(ident: str, pal: dict, size: int = 76) -> QPixmap:
    """圆形头像：圆形底 + 圆形裁剪，里面是矢量复刻的简笔笑脸。"""
    idx = sum(ord(c) for c in ident) % len(_AVATAR_COLORS)
    skin, ink, shirt = _AVATAR_COLORS[idx]
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 100.0

    # 圆形底 + 裁剪：圆外完全透明，视觉上就是一枚标准圆形头像。
    circle = QPainterPath()
    circle.addEllipse(QRectF(2 * s, 2 * s, 96 * s, 96 * s))
    p.setClipPath(circle)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(pal.get("card", "#FFFFFF")))
    p.drawEllipse(QRectF(2 * s, 2 * s, 96 * s, 96 * s))
    # 把整套小人收进圆内，腿和头发都不会被圆边切掉
    p.translate(6 * s, 5 * s)
    p.scale(0.88, 0.88)

    def pt(x, y):
        return QPointF(x * s, y * s)

    pen = QPen(QColor(ink), 2.2 * s)
    p.setPen(pen)
    # 身体（蓝色小背心）
    p.setBrush(QColor(shirt))
    p.drawRoundedRect(QRectF(34 * s, 65 * s, 32 * s, 24 * s),
                      5 * s, 5 * s)
    # 手臂 / 腿
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(pt(34, 72), pt(20, 62))
    p.drawLine(pt(66, 72), pt(81, 62))
    p.drawLine(pt(42, 89), pt(36, 98))
    p.drawLine(pt(58, 89), pt(65, 98))
    # 脑袋
    p.setBrush(QColor(skin))
    p.drawEllipse(QRectF(27 * s, 12 * s, 46 * s, 50 * s))
    # 头发
    for x, dx in ((38, -4), (48, -2), (58, 2), (68, 5)):
        p.drawLine(pt(x, 12), pt(x + dx, 4))
    # 眼睛 + 腮红 + 笑嘴
    p.setBrush(QColor(ink))
    p.drawEllipse(QRectF(39 * s, 34 * s, 3.4 * s, 4.4 * s))
    p.drawEllipse(QRectF(58 * s, 34 * s, 3.4 * s, 4.4 * s))
    p.setBrush(QColor("#F4A7A0"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(33 * s, 44 * s, 7 * s, 4 * s))
    p.drawEllipse(QRectF(61 * s, 44 * s, 7 * s, 4 * s))
    p.setPen(QPen(QColor(ink), 1.8 * s))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(41 * s, 41 * s, 19 * s, 14 * s),
              200 * 16, 140 * 16)
    p.end()
    return pm


def _plus_pixmap(pal: dict, size: int = 76) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(pal.get("card", "#F2F4F7")))
    p.drawEllipse(QRectF(8, 8, size - 16, size - 16))
    p.setPen(QPen(QColor(pal.get("text_muted", "#8A93A0")), 2.4))
    p.drawLine(QPointF(size / 2, size / 2 - 12),
               QPointF(size / 2, size / 2 + 12))
    p.drawLine(QPointF(size / 2 - 12, size / 2),
               QPointF(size / 2 + 12, size / 2))
    p.end()
    return pm


def _picker_qss(pal: dict) -> str:
    hover = pal.get("primary_hover", pal["primary"])
    return f"""
QDialog {{ background: {pal['window']}; }}
QLabel#pickerTitle {{ color: {pal['text']}; font-size: 15px; font-weight: 600; }}
QLabel#pickerHint {{ color: {pal['text_muted']}; font-size: 13px; }}
QCheckBox {{ color: {pal['text_sub']}; font-size: 13px; spacing: 7px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QToolButton#accountCard {{
    background: transparent; color: {pal['text']}; border: 2px solid transparent;
    border-radius: 12px; font-size: 13px; padding: 5px 7px 7px 7px;
}}
QToolButton#accountCard:checked {{
    border-color: {pal['primary']};
    background: {pal.get('primary_soft', pal.get('card', pal['window']))};
}}
QToolButton#accountCard:hover {{ border-color: {pal['primary']}; }}
QToolButton#addCard {{ background: transparent; border: none; padding: 5px; }}
QPushButton#loginPrimary {{
    background: {pal['primary']}; color: #ffffff; border: none;
    border-radius: 8px; font-size: 15px; font-weight: 600; padding: 10px 18px;
}}
QPushButton#loginPrimary:hover {{ background: {hover}; }}
QPushButton#loginPrimary:disabled {{ background: {pal['text_muted']}; }}
QScrollArea {{ background: transparent; border: none; }}
"""


class AccountPickerDialog(QDialog):
    """账号选择页；结果用 :meth:`choice` 读取，避免与 QDialog.result() 冲突。"""

    account_chosen = Signal(str, bool)

    def __init__(self, parent: Optional[QWidget] = None,
                 current_id: str | None = None, lang: str = "zh") -> None:
        super().__init__(parent)
        self._lang = lang
        self._pal = guide_palette()
        self.setStyleSheet(_picker_qss(self._pal))
        self.setWindowTitle("选择账号" if lang != "en" else "Choose account")
        self.setMinimumWidth(560)
        # 账号卡片 112px + 下方「自动登录」复选框 ~22px + 间距，滚动区至少
        # 要 150px 才不会被裁掉；再留出标题 / 动画 / 按钮 / 说明的空间。
        self.setMinimumHeight(580)

        self._accounts = instances.list_instances()
        ids = [str(a["id"]) for a in self._accounts]
        self._selected = (current_id if current_id in ids
                          else (ids[0] if ids else None))
        self._created: str | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 18)
        lay.setSpacing(12)

        title = QLabel("选择账号" if lang != "en" else "Choose account")
        title.setObjectName("pickerTitle")
        lay.addWidget(title, 0, Qt.AlignmentFlag.AlignHCenter)

        # 上方：现有的 5 帧登录流程动画（实时 QPainter 绘制，不依赖 GIF 插件）
        self.guide = LoginGuideWidget()
        lay.addWidget(self.guide)

        # 每个账号一列：圆形头像 + 昵称（QToolButton）→ 下面单独一个
        # 「自动登录」复选框。每个账号自己配自己的，勾选不会改变选中态。
        self._strip = QHBoxLayout()
        self._strip.setSpacing(10)
        strip_host = QWidget()
        strip_host.setLayout(self._strip)
        strip_host.setSizePolicy(QSizePolicy.Policy.Preferred,
                                 QSizePolicy.Policy.Preferred)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroller.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroller.setWidget(strip_host)
        # 垂直滚动条是关掉的，内容被裁掉就永远看不到：给足最小高度，
        # 让「头像 + 昵称 + 自动登录」三行完整落在可视区里。
        scroller.setMinimumHeight(150)
        scroller.setMaximumHeight(160)
        lay.addWidget(scroller)

        self._buttons: list[QToolButton] = []
        self._checks: dict[str, QCheckBox] = {}
        self._rebuild_strip()

        self.login_btn = QPushButton("登录" if lang != "en" else "Sign in")
        self.login_btn.setObjectName("loginPrimary")
        self.login_btn.setDefault(True)
        self.login_btn.setEnabled(self._selected is not None)
        self.login_btn.clicked.connect(self._on_login)
        lay.addWidget(self.login_btn)

        hint = QLabel("账号数据各自独立保存在本机；登录不触发同步"
                      if lang != "en" else
                      "Each account is stored locally; signing in does not sync")
        hint.setObjectName("pickerHint")
        hint.setWordWrap(True)
        hint.setMinimumHeight(38)
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter |
                          Qt.AlignmentFlag.AlignVCenter)
        # 不带 alignment 参数：让 QLabel 横向撑满，否则 wordWrap 会按
        # sizeHint 的窄宽度折成多行并互相重叠。
        lay.addWidget(hint)
        lay.addStretch(1)

    # ------------------------------------------------------------------ 内部

    def _auto_of(self, ident: str | None) -> bool:
        if not ident:
            return False
        return bool(next((a["auto_login"] for a in self._accounts
                          if a["id"] == ident), False))

    def _clear_strip(self) -> None:
        while self._strip.count():
            item = self._strip.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
                continue
            sub = item.layout()
            if sub is not None:
                while sub.count():
                    inner = sub.takeAt(0)
                    if inner.widget() is not None:
                        inner.widget().deleteLater()

    def _rebuild_strip(self) -> None:
        self._clear_strip()
        self._buttons = []
        self._checks = {}
        single = len(self._accounts) <= 1
        for entry in self._accounts:
            ident = str(entry["id"])
            col = QVBoxLayout()
            col.setSpacing(2)
            avatar = _avatar_pixmap(ident, self._pal)
            btn = QToolButton()
            btn.setObjectName("accountCard")
            btn.setProperty("ident", ident)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(QIcon(avatar))
            btn.setIconSize(avatar.size())
            btn.setText(str(entry["label"]))
            btn.setCheckable(True)
            btn.setChecked(ident == self._selected)
            btn.setFixedSize(104, 112)
            btn.clicked.connect(lambda _c=False, i=ident: self._select(i))
            col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

            chk = QCheckBox("自动登录" if self._lang != "en" else "Auto")
            chk.setProperty("ident", ident)
            # 单账号默认勾上，贴近常见登录页；多账号尊重各自已存标记。
            # 初始回填必须阻断信号：只是打开页面看一眼不该改写任何 meta，
            # 真正落盘由点「登录」时的 _persist_all_auto() 统一完成。
            chk.blockSignals(True)
            chk.setChecked(True if single else bool(entry["auto_login"]))
            chk.blockSignals(False)
            chk.toggled.connect(
                lambda checked, i=ident: instances.set_auto_login(i, checked))
            col.addWidget(chk, 0, Qt.AlignmentFlag.AlignHCenter)
            self._strip.addLayout(col)
            self._buttons.append(btn)
            self._checks[ident] = chk

        plus = _plus_pixmap(self._pal)
        add_col = QVBoxLayout()
        add_col.setSpacing(2)
        add = QToolButton()
        add.setObjectName("addCard")
        add.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        add.setIcon(QIcon(plus))
        add.setIconSize(plus.size())
        add.setText("")
        add.setFixedSize(104, 112)
        add.clicked.connect(self._on_add)
        add_col.addWidget(add, 0, Qt.AlignmentFlag.AlignHCenter)
        # 占位：让「+」和账号卡片底部对齐
        spacer = QLabel("")
        spacer.setFixedHeight(20)
        add_col.addWidget(spacer, 0, Qt.AlignmentFlag.AlignHCenter)
        self._strip.addLayout(add_col)
        self._strip.addStretch(1)

    def _select(self, ident: str) -> None:
        self._selected = ident
        for btn in self._buttons:
            btn.setChecked(btn.property("ident") == ident)
        self.login_btn.setEnabled(True)

    def _persist_all_auto(self) -> None:
        """点登录时把所有卡片的勾选一次性写回各自 instance.json。"""
        for ident, chk in self._checks.items():
            instances.set_auto_login(ident, chk.isChecked())

    def _on_add(self) -> None:
        prompt = ("账号昵称（可选）" if self._lang != "en"
                  else "Account name (optional)")
        text, ok = QInputDialog.getText(
            self, "新建账号" if self._lang != "en" else "New account", prompt)
        if not ok:
            return
        try:
            entry = instances.create_instance(text, self._lang)
        except (RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "新建账号", str(exc))
            return
        self._persist_all_auto()
        # 完成账号创建后直接进主界面，不再要求二次登录。
        self._created = str(entry["id"])
        self._selected = self._created
        self._accounts = instances.list_instances()
        instances.set_auto_login(self._created, False)
        self.account_chosen.emit(self._created, False)
        self.accept()

    def _on_login(self) -> None:
        if not self._selected:
            return
        self._persist_all_auto()
        auto = self._checks.get(self._selected, None)
        self.account_chosen.emit(
            self._selected, bool(auto.isChecked()) if auto else False)
        self.accept()

    # ------------------------------------------------------------------ 对外

    def choice(self) -> tuple[str, bool]:
        """返回 ``(账号 id, 该账号是否自动登录)``；不使用 QDialog.result()。"""
        chk = self._checks.get(self._selected or "")
        return (self._selected or "", bool(chk.isChecked()) if chk else False)

    def created_id(self) -> str | None:
        return self._created
