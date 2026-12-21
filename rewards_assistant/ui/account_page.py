# -*- coding: utf-8 -*-
"""账户切换页：主窗口页面栈的第一屏，扁平化单页设计。

单页完成「选账户 / 建账户 / 改账户 / 删账户 / 拖卡片排序」，没有分页选项
卡、品牌图标、大标题和段落说明：顶部是「返回」与账号计数，紧接着就是账号
卡片列表底部是「+」与「打开」两个分开、同款式的按键（同一行、同高、
同一套蓝底白字 QSS，「打开」只用文字不带图标）。顶部「‹」返回键与积分日历左侧翻页键同款
（30×26 的 calNavBtn 符号键），不随语言切换文案。独立入口页
（``standalone=True``）没有上级页面可返回，不创建返回键，顶部只有账号计数。
当前账号的昵称显示为
绿色、昵称前有绿色呼吸圆点标识，其它账号昵称与圆点位都保持默认。
账号卡是 3 列 × 2 行统一网格（无分隔线）：
首列跨两行放 48px 头像、15px 圆形对钩与「自动登录」，三者水平居中、
纵向等间距 3px；上排中列放昵称与积分、末列放「管理账户」胶囊键，下排中列
放运行状态、末列放「删除账户」胶囊键，下排三项共用底边，中列三项共用左边界
（未选灰色空心圆 / 选中绿底白对钩），勾选结果只写该账号自己的标记；卡片展示
「运行中 / 未运行」与「已登录 / 未登录」两组短状态；没有单选圆点，选中由淡蓝底、主题蓝
细边表示，**全页不使用任何投影 / 渐变**。卡片可直接按住拖动重排。列表下方
的「+」和卡片的管理键都在本页内联展开编辑区（管理时插在该卡片下方），
不弹新窗口；只有删除确认沿用对话框。

语言完全由设置页的 ``ui_language`` 统一控制：本页只按 ``window.lang``
把文案表套到控件上，**不提供任何语言切换按键**；设置页换语言会重建整个
页面栈，本页随之换文案。切入时页面元素由 ``effects.stagger_enter`` 依次
出现。

自动登录按账号分别写在它自己的 instance.json 里。本页只发信号，业务一律
交给 ``ModernMainWindow``：切换别的账号要另起独立进程（一个进程只绑定一个
账号），删除当前账号还要关掉本窗口。
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

from PySide6.QtCore import QMimeData, QPoint, QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QDrag, QFont, QIcon, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QToolButton,
    QVBoxLayout, QWidget,
)

DRAG_MIME = "application/x-msrewards-account"
CARD_RADIUS = 14      # 扁平化圆角，选中 / 拖放提示共用一份样式
# 卡片统一网格：首列 48px、末列 104px，中列弹性；列距 / 行距 / 外边距全卡一致
CARD_COL_AVATAR = 48
CARD_COL_ACTION = 104
CARD_BTN_H = 36
CARD_GAP = 10
CARD_STACK_GAP = 3   # 首列头像 / 对钩 / 自动登录三者的纵向等间距
# 当前账号呼吸圆点：占中列左侧一小段，所有卡片都留同样的占位以保住左对齐
CARD_DOT_W = 10
CARD_DOT_H = 22       # 与昵称行同高，圆点垂直居中
CARD_DOT_GAP = 6
CARD_DOT_RESERVE = CARD_DOT_W + CARD_DOT_GAP
# 列表末尾两个独立、同款式的按键：左「+」右「打开」，共用一套样式与行高，
# 宽度由布局等分（各占主界面宽度一半），不再写死像素宽度
CARD_ACTION_H = 36
CARD_ACTION_GAP = 8


def _card_style(pal: Dict[str, str], selected: bool,
                edge: str = "") -> str:
    """扁平选中态：淡蓝底 + 主题蓝细边；无投影、无渐变、无叠加边框。

    左侧不再另加 border-left 强调条：QSS 里 border 与 border-left 叠加会在
    左边缘画出两条宽窄不一的线（截图里的「左边框重复」），选中态只由
    一圈细边与底色区分。边框宽度恒为 1px：选中与否不改变内容区几何，
    所有卡片才能共用同一套网格、严格同高。
    """
    bg = pal["primary_soft"] if selected else pal["card"]
    border = pal["primary"] if selected else pal["border"]
    width = 1
    return (f"QFrame#acctCard {{ background: {bg}; "
            f"border: {width}px solid {border}; "
            f"border-radius: {CARD_RADIUS}px; {edge} }}")

from rewards_assistant.core import instances
from rewards_assistant.core.config import instance_id
from rewards_assistant.ui import theme

# 账户切换页自己的中英文文案。语言由设置页 ui_language 统一决定，本页
# 只读 window.lang 套用，不提供切换控件。
ACCOUNT_I18N = {
    "zh": {
        "count": "共 {n} 个账号",
        "manage": "管理账户", "delete": "删除账户",
        "points": "{n:,} 积分", "points_unknown": "-- 积分",
        "today": "今日 {n:,} 积分", "today_unknown": "今日 -- 积分",
        "running": "运行中", "not_running": "未运行",
        "signed_in": "已登录", "signed_out": "未登录",
        "auto_login": "自动登录", "enter": "打开",
        "name_placeholder": "账户名称", "cancel": "取消",
        "create": "创建", "save": "保存",
        "delete_title": "删除账户",
        "delete_q1": "将删除「{label}」的积分、设置与登录状态，不可恢复。继续？",
        "delete_q2": "最后确认：立即清除该账户的全部本机数据？",
        "empty": "还没有账户，请先创建",
        "reordered": "已调整账户顺序",
        "busy": "该账户正在运行，请先关闭它的窗口",
        "delete_cancelled": "已取消删除账户",
        "updated": "账户资料已更新",
        "created": "账户已创建，点「打开」进入",
        "dup_title": "该账号已登录",
        "dup_body": "「{label}」已登录，不能重复打开。\n是否切换到它已经打开的窗口？",
        "dup_switch": "切换到它的窗口", "dup_cancel": "留在本页",
    },
    "en": {
        "count": "{n} accounts",
        "manage": "Manage", "delete": "Delete",
        "points": "{n:,} pts", "points_unknown": "-- pts",
        "today": "Today {n:,} pts", "today_unknown": "Today -- pts",
        "running": "Running", "not_running": "Not running",
        "signed_in": "Signed in", "signed_out": "Signed out",
        "auto_login": "Auto login", "enter": "Open",
        "name_placeholder": "Account name", "cancel": "Cancel",
        "create": "Create", "save": "Save",
        "delete_title": "Delete account",
        "delete_q1": "Delete points, settings and sign-in state for "
                     "\"{label}\"? This cannot be undone.",
        "delete_q2": "Final confirmation: erase all local data for "
                     "this account now?",
        "empty": "No accounts yet. Create one first.",
        "reordered": "Account order updated",
        "busy": "This account is running; close its window first",
        "delete_cancelled": "Deletion cancelled",
        "updated": "Account updated",
        "created": "Account created. Click \"Open\" to enter.",
        "dup_title": "Account already signed in",
        "dup_body": "\"{label}\" is already signed in and cannot be opened "
                    "again.\nSwitch to its existing window?",
        "dup_switch": "Switch to its window", "dup_cancel": "Stay here",
    },
}

def _t(lang: str, key: str, **kwargs) -> str:
    """账号页文案统一入口；未知键回落到中文，再回落到键名。"""
    text = ACCOUNT_I18N.get(lang, ACCOUNT_I18N["zh"]).get(
        key, ACCOUNT_I18N["zh"].get(key, key))
    return text.format(**kwargs) if kwargs else text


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


class CircleCheck(QPushButton):
    """圆形对钩复选框：未选中灰色空心圆，选中绿底白色对钩。

    **完全自绘**：QSS 的 ``border-radius`` 在 15px 的 QPushButton 上会被
    QStyle 的按钮面板盖成方形（截图里的蓝色方块就是这个原因），因此不依赖
    样式表 / 图标，直接用 QPainter 画圆与矢量对钩，跨平台形状一致。
    """

    SIZE = 15

    def __init__(self, pal: Dict[str, str], checked: bool = False,
                 parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("acctCheck")
        self.setCheckable(True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # 自绘异形控件必须声明背景透明，否则 Qt 会先填一块方形窗口底色，
        # 圆形外面看起来仍是方块。
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._pal = pal
        self.toggled.connect(self.update)
        self.setChecked(bool(checked))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        on = self.isChecked()
        ink = QColor(self._pal["success"] if on else self._pal["text_muted"])
        p.setPen(QPen(ink, 2))
        p.setBrush(QBrush(ink) if on else Qt.BrushStyle.NoBrush)
        r = self.SIZE / 2 - 1.0
        p.drawEllipse(QPointF(self.SIZE / 2, self.SIZE / 2), r, r)
        if on:
            pen = QPen(QColor("#ffffff"), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            u = self.SIZE / 16.0
            p.drawLine(QPointF(3.2 * u, 8.4 * u), QPointF(6.8 * u, 12.0 * u))
            p.drawLine(QPointF(6.8 * u, 12.0 * u), QPointF(13.0 * u, 4.4 * u))
        p.end()

    def refresh_palette(self, pal: Dict[str, str]) -> None:
        self._pal = pal
        self.update()


class BreathingDot(QWidget):
    """当前账号标识：绿色小圆点缓慢呼吸；非当前账号只占位、不绘制。

    自绘而非 QSS 圆角，避免 QStyle 的按钮面板把它盖成方块；60ms 的
    QTimer 只在控件可见时跳动，卡片被隐藏 / 销毁后不空转。
    """

    RADIUS = 4.0

    def __init__(self, pal: Dict[str, str], active: bool = False,
                 parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(CARD_DOT_W, CARD_DOT_H)
        self.setObjectName("acctCurrentDot")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._pal = pal
        self._active = bool(active)
        self._ticks = 0
        self._alpha = 1.0
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)

    def is_active(self) -> bool:
        return self._active

    def refresh_palette(self, pal: Dict[str, str]) -> None:
        self._pal = pal
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._active and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self) -> None:
        self._ticks += 1
        # 0.45 ~ 1.0 之间缓慢呼吸，周期约 1.6s
        self._alpha = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(
            self._ticks * 2 * math.pi / 26))
        self.update()

    def paintEvent(self, _event) -> None:
        if not self._active:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = QColor(self._pal["success"])
        c.setAlpha(int(255 * self._alpha))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(c))
        p.drawEllipse(QPointF(CARD_DOT_W / 2, CARD_DOT_H / 2),
                      self.RADIUS, self.RADIUS)
        p.end()


class AccountCard(QFrame):
    """一张账号卡：3 列 × 2 行统一网格，按参考截图排布。

        首列（跨两行）   (0,1) 昵称+积分     (0,2) 管理账户胶囊键
        头像/对钩/文字   (1,1) 运行状态       (1,2) 删除账户胶囊键

    三条硬对齐规则：
    * 首列头像 / 圆形对钩 / 「自动登录」水平居中同一中轴，纵向等间距 3px；
    * 下排「自动登录」/ 运行状态 / 删除账户三者共用一条底边；
    * 中列昵称 / 积分 / 运行状态三者共用一条左边界。

    当前账号的昵称变绿、昵称前有绿色呼吸圆点（``BreathingDot``）；圆点位
    对所有卡片都固定占位 16px（10px 圆点 + 6px 间距），非当前账号不绘制，
    因此三条对齐规则与逐卡几何都不受标识影响。

    首列 48px、末列 104px、中列弹性，12px 外边距与 10px 行列距全卡一致，
    上排行 stretch 吸收余量、下排贴底；没有分隔线，所有卡片同高同行高。

    圆形对钩未选中是灰色空心圆，选中是绿底白色对钩；自动登录是**这张卡
    自己账号**的属性，既不放在页面底部，也不重复出现在设置页。
    没有单选圆点：选中态是淡蓝底 + 2px 主题蓝细边，无投影、无叠加边框。
    状态只有「运行中 / 未运行」和「已登录 / 未登录」两种短文案，来源都是
    ``instances.account_status()`` 的本地只读判据，不联网、不解密凭证。
    按住卡片拖动即可重排：按下仍照常选中，移动超过阈值才启动 QDrag。
    """

    clicked = Signal(str)
    manage_requested = Signal(str)
    delete_requested = Signal(str)
    auto_login_toggled = Signal(str, bool)

    def __init__(self, entry: dict, pal: Dict[str, str], lang: str = "zh",
                 parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("acctCard")
        self.ident = str(entry["id"])
        self._selected = False
        self._press_pos: Optional[QPoint] = None
        # 3 列 × 2 行统一网格（按参考截图排布）：
        #   (0,0)+(1,0) 首列：头像 / 对钩 / 自动登录，跨两行等间距竖排
        #   (0,1) 昵称+积分   (0,2) 管理账户
        #   (1,1) 运行状态     (1,2) 删除账户
        # 下排三个元素（自动登录、状态、删除账户）共用同一条底边；中列的
        # 昵称 / 积分 / 状态共用同一条左边。没有分隔线。
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 12, 12, 12)
        grid.setHorizontalSpacing(CARD_GAP)
        grid.setVerticalSpacing(CARD_GAP)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)      # 余量给上排，下排贴底

        center = Qt.AlignmentFlag.AlignHCenter
        self.first_col = QVBoxLayout()
        self.first_col.setSpacing(CARD_STACK_GAP)
        self.first_col.addStretch(1)   # 整组贴网格底边
        avatar = QLabel()
        avatar.setFixedSize(CARD_COL_AVATAR, CARD_COL_AVATAR)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setPixmap(account_avatar(str(entry["icon"]),
                                        str(entry["color"]), CARD_COL_AVATAR, pal))
        self.first_col.addWidget(avatar, 0, center)
        self.auto_check = CircleCheck(pal, bool(entry.get("auto_login")))
        self.auto_check.toggled.connect(
            lambda on: self.auto_login_toggled.emit(self.ident, bool(on)))
        self.first_col.addWidget(self.auto_check, 0, center)
        self.auto_label = QLabel(_t(lang, "auto_login"))
        self.auto_label.setObjectName("tiny")
        self.auto_label.setFixedWidth(CARD_COL_AVATAR)
        self.auto_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.auto_label.setStyleSheet(f"color: {pal['text_sub']}; font-size: 11px;")
        self.first_col.addWidget(self.auto_label, 0, center)
        grid.addLayout(self.first_col, 0, 0, 2, 1)

        # (0,1) 中列上排：当前账号呼吸圆点 + 昵称 / 积分信息块。
        # 圆点位对每张卡都固定占位（非当前账号不绘制），因此昵称 / 积分 /
        # 下排状态三者的左边界与逐卡几何完全一致。
        is_current = bool(entry.get("current"))
        mid_top = QHBoxLayout()
        mid_top.setSpacing(CARD_DOT_GAP)
        self.current_dot = BreathingDot(pal, is_current)
        mid_top.addWidget(self.current_dot, 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(4)
        label = str(entry["label"])
        name = QLabel(label)
        name.setObjectName("acctName")
        f = QFont(name.font())
        f.setPointSize(13)
        f.setBold(True)
        name.setFont(f)
        if is_current:
            # 只有当前账号的昵称变绿；其它账号沿用默认配色，不动样式。
            name.setStyleSheet(f"color: {pal['success']};")
        col.addWidget(name)
        av, today = entry.get("available"), entry.get("today")
        av_txt = (_t(lang, "points", n=int(av)) if isinstance(av, int)
                  else _t(lang, "points_unknown"))
        td_txt = (_t(lang, "today", n=int(today)) if isinstance(today, int)
                  else _t(lang, "today_unknown"))
        pts = QLabel(f"{av_txt} · {td_txt}")
        pts.setObjectName("body")
        pts.setStyleSheet(f"font-size: 11px; color: {pal['text_sub']};")
        col.addWidget(pts)
        col.addStretch(1)
        mid_top.addLayout(col, 1)
        grid.addLayout(mid_top, 0, 1, Qt.AlignmentFlag.AlignTop)

        # 图标 + 四字说明一眼能对上功能；操作对象由信号带这张卡的账号 id。
        buttons = []
        for kind, text, slot in (("manage", _t(lang, "manage"), self.manage_requested),
                                  ("delete", _t(lang, "delete"), self.delete_requested)):
            b = QPushButton(text)
            b.setObjectName("acctCardBtn")
            b.setProperty("kind", kind)
            b.setIcon(QIcon(tool_pixmap(kind, pal, 18)))
            b.setIconSize(QSize(18, 18))
            b.setFixedWidth(CARD_COL_ACTION)
            b.setFixedHeight(CARD_BTN_H)
            b.clicked.connect(lambda _c=False, s=slot: s.emit(self.ident))
            buttons.append(b)
        grid.addWidget(buttons[0], 0, 2, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(buttons[1], 1, 2, Qt.AlignmentFlag.AlignBottom)

        run_txt = _t(lang, "running" if entry.get("running") else "not_running")
        login_txt = _t(lang, "signed_in" if entry.get("logged_in")
                       else "signed_out")
        state = QLabel(f"{run_txt}  ·  {login_txt}")
        state.setObjectName("acctState")
        state.setAlignment(Qt.AlignmentFlag.AlignLeft |
                           Qt.AlignmentFlag.AlignVCenter)
        ink = theme.current()["success"] if entry.get("running") else pal["text_muted"]
        state.setStyleSheet(f"color: {ink}; font-size: 12px;")
        # 下排三项共用底边；状态文字前留与呼吸圆点同宽的占位，
        # 让它与中列的昵称 / 积分共用同一条左边界。
        mid_bottom = QHBoxLayout()
        mid_bottom.setSpacing(0)
        spacer = QWidget()
        spacer.setFixedWidth(CARD_DOT_RESERVE)
        mid_bottom.addWidget(spacer)
        mid_bottom.addWidget(state, 1)
        grid.addLayout(mid_bottom, 1, 1, Qt.AlignmentFlag.AlignBottom)

        # 头像 / 昵称 / 积分 / 状态都是子控件，默认会吞掉鼠标按下事件，
        # 用户点这些最显眼的位置反而选不中账号。让非按钮子控件穿透到整张
        # 卡片，任意位置都能选中；圆形对钩与两个操作键是例外，必须能点。
        for child in self.findChildren(QWidget):
            if not isinstance(child, QPushButton):
                child.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_selected(self, on: bool) -> None:
        self._selected = bool(on)
        self.setStyleSheet(_card_style(theme.current(), self._selected))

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
            self.page.set_status(_t(self.page.lang, "reordered"))


class InlineAccountEditor(QWidget):
    """本页内联编辑区：名称 + 头像 + 确定 / 取消，不弹任何新窗口。

    创建与卡片里的管理键共用同一块区域，用 ``mode`` 区分提交动作。
    """

    def __init__(self, pal: Dict[str, str], on_ok, on_cancel,
                 lang: str = "zh", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("acctEditor")
        self.lang = lang
        self.mode = "create"
        self._choice_index = 0
        self._look_buttons: List[QToolButton] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 6, 2, 2)
        lay.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("body")
        self.name_edit.setPlaceholderText(_t(lang, "name_placeholder"))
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
        self.cancel_btn = QPushButton(_t(lang, "cancel"))
        self.cancel_btn.setObjectName("acctBack")
        self.cancel_btn.clicked.connect(on_cancel)
        row.addWidget(self.cancel_btn, 1)
        self.ok_btn = QPushButton(_t(lang, "create"))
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
        self.ok_btn.setText(_t(self.lang, "create" if mode == "create" else "save"))
        idx = next((i for i, (ic, col, _) in enumerate(APPEARANCES)
                    if ic == icon and col == color), 0)
        self.choose_look(idx)
        self.show()
        self.name_edit.setFocus()

    def set_language(self, lang: str) -> None:
        """只换文案与占位符，外观图标由 refresh_icons 单独刷新。"""
        self.lang = lang
        self.name_edit.setPlaceholderText(_t(lang, "name_placeholder"))
        self.cancel_btn.setText(_t(lang, "cancel"))
        self.ok_btn.setText(_t(lang, "create" if self.mode == "create" else "save"))

    def refresh_icons(self, pal: Dict[str, str]) -> None:
        for i, b in enumerate(self._look_buttons):
            icon, color, _ = APPEARANCES[i]
            b.setIcon(QIcon(account_avatar(icon, color, 40, pal)))


class AccountPage(QWidget):
    """账户切换：主窗口页面栈第一屏，单页完成选择与新建。

    ``standalone`` 用于「再启动类入口」弹出的独立账号入口页：没有上级页面
    可返回，因此不创建返回键，入场清单里也不含它。
    """

    account_entered = Signal(str)
    account_created = Signal(str)
    account_delete_requested = Signal(str)
    back_requested = Signal()

    def __init__(self, window=None, parent=None, standalone: bool = False) -> None:
        super().__init__(parent)
        self.window = window
        self.standalone = bool(standalone)
        self.lang = "en" if getattr(window, "lang", "zh") == "en" else "zh"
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
        if not self.standalone:
            # 与「积分日历」的左侧翻页键同款：符号、30×26、calNavBtn 样式；
            # 不随语言切换文案，也没有投影 / 渐变 / hero 大圆角块。
            # 独立入口页没有上级页面，压根不创建这个键。
            self.back_btn = QPushButton("‹")
            self.back_btn.setObjectName("calNavBtn")
            self.back_btn.setFixedSize(30, 26)
            self.back_btn.clicked.connect(self.back_requested.emit)
            top.addWidget(self.back_btn)
        top.addStretch(1)
        # 右侧只放一个轻量的账号计数，不放任何语言 / 设置类按键：
        # 语言由设置页的 ui_language 统一控制。
        self.count_label = QLabel("")
        self.count_label.setObjectName("tiny")
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignRight |
                                     Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.count_label)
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
            self._pal, self._on_editor_ok, self._on_editor_cancel, self.lang)

        # 「+」与「打开」是同一行里两个分开的按键，共用同一套 QSS：
        # 都是蓝底白字、同高、同圆角，中间留固定间距，各自独立可点。
        # 水平策略 Ignored + 相同 stretch：两者严格平分整行，各占主界面
        # 宽度的一半；不再写死像素宽度，也不用绝对定位。
        self.actions_row = QHBoxLayout()
        self.actions_row.setSpacing(CARD_ACTION_GAP)
        wide = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.add_btn = QPushButton("+", self.cards_host)
        self.add_btn.setObjectName("acctAdd")
        self.add_btn.setFixedHeight(CARD_ACTION_H)
        self.add_btn.setSizePolicy(wide)
        self.add_btn.clicked.connect(self._on_add_clicked)
        self.enter_btn = QPushButton(_t(self.lang, "enter"), self.cards_host)
        self.enter_btn.setObjectName("acctOpen")
        self.enter_btn.setFixedHeight(CARD_ACTION_H)
        self.enter_btn.setSizePolicy(wide)
        self.enter_btn.clicked.connect(self._on_enter)
        self.actions_row.addWidget(self.add_btn, 1)
        self.actions_row.addWidget(self.enter_btn, 1)
        self.cards_lay.addLayout(self.actions_row)
        # 编辑区紧跟这一行：展开时就在刚才点加号的位置，不会被滚动区
        # 的拉伸推到页面底部。refresh() 会保留这一行与编辑区并重新挂。
        self.cards_lay.addWidget(self.editor)

        # 管理 / 删除已经融进每张卡片最右侧，不再有底部工具卡 / 操作区。
        outer.addLayout(lay, 1)

        self.status = QLabel("")
        self.status.setObjectName("tiny")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self.status)

    # ------------------------------------------------------------ 语言 / 数据
    def set_language(self, lang: str) -> None:
        """套用设置页决定的语言；本页没有切换入口，只能被外部驱动。"""
        self.lang = "en" if lang == "en" else "zh"
        # 返回键是符号，与语言无关；其余文案按语言表套用。
        self.enter_btn.setText(_t(self.lang, "enter"))
        self.editor.set_language(self.lang)
        self.refresh()

    def refresh(self) -> None:
        """重建卡片列表；不持有旧控件引用，切主题重建也不会访问已删对象。"""
        self._pal = theme.current()
        kept: List = []
        while self.cards_lay.count():
            item = self.cards_lay.takeAt(0)
            w = item.widget()
            if w is self.editor:
                w.setParent(None)             # 保留编辑区，稍后重新挂到按键行后
                kept.append(item)
                continue
            if item.layout() is self.actions_row:
                kept.append(item)             # 「+」「打开」是常驻控件，不重建
                continue
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._cards = []
        self._drop_hint = -1
        entries = instances.account_summaries()
        ids = [str(e["id"]) for e in entries]
        if self._selected not in ids:
            # 本窗口绑定的账号优先；所有账号地位相同，没有「默认账号」特权。
            cur = instance_id()
            self._selected = cur if cur in ids else (ids[0] if ids else None)
        for e in entries:
            card = AccountCard(e, self._pal, self.lang)
            card.clicked.connect(self._select)
            card.manage_requested.connect(self._manage)
            card.delete_requested.connect(self._delete)
            card.auto_login_toggled.connect(self._on_auto_login_toggled)
            self.cards_lay.addWidget(card)
            self._cards.append(card)
        # 「+」「打开」与编辑区紧跟在已有账户下面，按原顺序放回。
        for item in kept:
            self.cards_lay.addItem(item)
        self._attach_editor()
        self.cards_lay.addStretch(1)
        self._sync_selection()
        self.count_label.setText(_t(self.lang, "count", n=len(entries)))
        self.enter_btn.setEnabled(bool(entries))
        if not entries:
            self.status.setText(_t(self.lang, "empty"))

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
                edge = f"border-top: 1px solid {pal['primary']};"
            elif index == len(self._cards) and i == len(self._cards) - 1:
                edge = f"border-bottom: 1px solid {pal['primary']};"
            if edge:
                card.setStyleSheet(_card_style(
                    pal, card.ident == self._selected, edge))

    def _on_auto_login_toggled(self, ident: str, on: bool) -> None:
        """卡片上的圆形对钩：只写这张卡自己账号的标记，与选中项无关。

        不在这里触发 refresh：重建卡片会让刚点过的按钮被销毁，打断淡入
        动画与焦点；下次进入本页时 refresh 会重新读到落盘后的状态。
        """
        instances.set_auto_login(ident, bool(on))

    def _select(self, ident: str) -> None:
        self._selected = ident
        self._sync_selection()
        self.status.setText("")

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def enter_widgets(self) -> list:
        """打开账号页时依次出现的元素：顶部 → 卡片 → 加号 / 打开 → 状态行。

        顺序与视觉阅读顺序一致；``effects.stagger_enter`` 按 85ms 错开
        逐项淡入，整页不再做滑入 / 整体淡入，层次感来自先后出现。
        """
        head = ([self.count_label] if self.standalone
                else [self.back_btn, self.count_label])
        return [*head, *self._cards, self.add_btn, self.enter_btn, self.status]

    # ------------------------------------------------------------ 动作
    def _on_enter(self) -> None:
        if self._selected:
            self.account_entered.emit(self._selected)

    def _item_index(self, target) -> int:
        """在 cards_lay 里找 widget 或子布局所在的下标，找不到返回 -1。"""
        for i in range(self.cards_lay.count()):
            item = self.cards_lay.itemAt(i)
            if item.widget() is target or item.layout() is target:
                return i
        return -1

    def _attach_editor(self, after: Optional[AccountCard] = None) -> None:
        """默认挂在「+」「打开」那一行后面；管理某张卡片时移到它正下方。"""
        idx = self.cards_lay.indexOf(self.editor)
        if idx >= 0:
            self.cards_lay.takeAt(idx)
            self.editor.setParent(None)
        anchor = after if after is not None else self.actions_row
        pos = self._item_index(anchor)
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
        self.status.setText(_t(self.lang, "updated"))

    def _on_add_clicked(self) -> None:
        """「+」在本页列表下方展开编辑区，不弹新窗口、不切页面。"""
        self._attach_editor()
        self.add_btn.hide()
        self.editor.open_for("create")
        self.status.setText("")

    def _create_account(self, label: str, icon: str = "", color: str = "") -> None:
        """建完只把新账号选中，不另起进程；等用户点「打开」再进入。"""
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
        self.status.setText(_t(self.lang, "created"))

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
            self.status.setText(_t(self.lang, "busy"))
            return
        entries = {str(e["id"]): e for e in instances.list_instances()}
        label = str((entries.get(ident) or {}).get("label") or ident)
        buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        if QMessageBox.question(
                self, _t(self.lang, "delete_title"),
                _t(self.lang, "delete_q1", label=label),
                buttons, QMessageBox.StandardButton.No) != \
                QMessageBox.StandardButton.Yes:
            return
        if QMessageBox.question(
                self, _t(self.lang, "delete_title"),
                _t(self.lang, "delete_q2"),
                buttons, QMessageBox.StandardButton.No) != \
                QMessageBox.StandardButton.Yes:
            self.status.setText(_t(self.lang, "delete_cancelled"))
            return
        self.account_delete_requested.emit(ident)
        self.refresh()

    # ------------------------------------------------------------ 主题
    def apply_theme(self) -> None:
        self._pal = theme.current()
        self.editor.refresh_icons(self._pal)
        self.refresh()
