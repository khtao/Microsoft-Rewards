# -*- coding: utf-8 -*-
"""复刻界面的可复用 Qt 组件：圆环、卡片、开关、分段器、任务行、日历格子。

这里只做展示；数据由 ``viewmodel`` 提供，业务由 ``main_window`` 编排。
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QPointF,
                            QRectF, Qt, QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from rewards_assistant.ui import theme, viewmodel as vm
from rewards_assistant.ui.layout import clear_layout


# ---------------------------------------------------------------- 圆环进度

class RingProgress(QAbstractButton):
    """蓝色圆环 + 中间百分比；**它本身就是「刷新」按钮**。

    对齐插件版圆环的 hover 观感：鼠标进入时光晕呼吸、弧线轻微外扩、末端
    出现高光点、中心数字微微放大，同时下方小字由「今日任务」变成「点击刷新」；
    移出即恢复。点击发 ``clicked``，由 HomePage 接到 ``Application.sync_now()``
    —— 手动刷新只有这一个显式入口，任务卡头部不设文字按钮。
    运行 / 同步期间 ``setEnabled(False)``，视觉变淡且不响应点击。
    """

    def __init__(self, parent=None, size: int = 188) -> None:
        super().__init__(parent)
        self._size = size
        self._value = 0.0
        self._target = 0.0
        self._has_value = False       # 首次渲染不动画，避免启动瞬间显示 0%
        self._caption = "今日任务"
        self._refresh_caption = "点击刷新"
        self._score = ""                # 圆环第三行：「95 / 95 分」
        self._animate = True
        self._hovered = False
        self._hover_phase = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(1500)
        self._hover_anim.setLoopCount(-1)     # 持续呼吸，直到鼠标移出
        self._hover_anim.setStartValue(0.0)
        self._hover_anim.setKeyValueAt(0.5, 1.0)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._hover_anim.valueChanged.connect(self._on_hover_phase)
        # 数值动画：对齐插件版 SVG stroke-dashoffset 的 760ms ease-out
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # ------------------------------------------------------------ 文案 / 数值

    def set_caption(self, text: str) -> None:
        self._caption = text
        self.update()

    def set_refresh_caption(self, text: str) -> None:
        """多语言：hover 时圆环内显示的「点击刷新 / Click to refresh」。

        刻意不用 ↻ / ⟳ 之类符号：部分 CJK 字体缺字会渲染成方块或空心圆。
        """
        self._refresh_caption = str(text)
        self.update()

    def set_score(self, text: str) -> None:
        """圆环第三行：已得 / 满分（``95 / 95 分``）。"""
        self._score = str(text or "")
        self.update()

    def score(self) -> str:
        return self._score

    def set_animate(self, enabled: bool) -> None:
        self._animate = bool(enabled)
        if not enabled:
            self._anim.stop()
            self._value = self._target
            self.update()

    def set_value(self, percent: int, animate: bool = True) -> None:
        self._target = float(max(0, min(100, int(percent))))
        instant = (not self._has_value or not (self._animate and animate))
        self._anim.stop()
        if instant:
            self._has_value = True
            self._value = self._target
            self.update()
            return
        self._anim.setStartValue(float(self._value))
        self._anim.setEndValue(self._target)
        self._anim.setDuration(vm.RING_ANIM_MS)
        self._anim.start()

    def _on_anim(self, value) -> None:
        self._value = float(value)
        self.update()

    # ------------------------------------------------------------ hover 呼吸

    def _on_hover_phase(self, value) -> None:
        self._hover_phase = float(value)
        self.update()

    def _start_hover(self) -> None:
        if not self.isEnabled():
            return
        self._hovered = True
        self._hover_anim.start()
        self.update()

    def _stop_hover(self) -> None:
        self._hovered = False
        self._hover_anim.stop()
        self._hover_phase = 0.0
        self.update()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self._start_hover()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._stop_hover()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self._stop_hover()

    def hover_phase(self) -> float:
        """供离屏渲染 / 回归断言读取当前呼吸相位。"""
        return self._hover_phase

    def is_hovered(self) -> bool:
        return self._hovered

    def paint_geometry(self, phase: float | None = None):
        """一次算出全部绘制几何，保证**任何 hover 相位都不出界**。

        halo 笔宽最大 29.5px（半宽 14.75），加上 100% 满圆时 12 点方向
        RoundCap 与末端高光点都朝径向外溢，需要留足边界余量。

        相位增大时圆环**向内**收缩（inset 变大），光晕变宽/变亮、弧线
        加粗、高光点变大、字号微增 —— 呼吸感不靠向外顶，边界永远圆润。
        返回值 ``(inset, arc_w, halo_w, tip_r, outer_margin)``，其中
        ``outer_margin`` 是最外侧绘制元素到 widget 边缘的余量，必须 > 0。
        """
        ph = 0.0 if phase is None else max(0.0, min(1.0, float(phase)))
        inset = 19.0 + 2.0 * ph
        arc_w = 12.0 + 1.5 * ph
        halo_w = arc_w + 7.0 + 4.0 * ph
        tip_r = 3.0 + 2.0 * ph
        outer = inset - max(halo_w / 2.0, arc_w / 2.0, tip_r)
        return inset, arc_w, halo_w, tip_r, outer

    # ------------------------------------------------------------ 绘制

    def paintEvent(self, _event) -> None:
        c = theme.current()
        phase = self._hover_phase
        inset, width, halo_width, tip_r, _margin = self.paint_geometry(phase)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.5)
        rect = QRectF(inset, inset, self.width() - 2 * inset,
                      self.height() - 2 * inset)
        base = QPen(QColor(c["track"]), width, Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap)
        p.setPen(base)
        p.drawArc(rect, 90 * 16, -360 * 16)
        if self._value > 0:
            span = -int(360 * 16 * self._value / 100.0)
            moving = self._anim.state() == QAbstractAnimation.State.Running
            ring_color = c.get("hero_blue", c["primary"])
            glow = QColor(ring_color)
            # 静止淡光晕 34；数值动画中 74；hover 呼吸最高到 128
            glow.setAlpha(max(34, 74 if moving else 34, int(34 + 94 * phase)))
            halo = QPen(glow, halo_width, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap)
            p.setPen(halo)
            p.drawArc(rect, 90 * 16, span)
            arc = QPen(QColor(c["primary_hover"] if self._hovered
                              else ring_color),
                       width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(arc)
            p.drawArc(rect, 90 * 16, span)
            # 末端高光点：只在 hover 时出现，半径随相位脉动
            if phase > 0.02:
                ang = math.radians(90 - 360 * self._value / 100.0)
                r = rect.width() / 2.0
                ex = rect.center().x() + r * math.cos(ang)
                ey = rect.center().y() - r * math.sin(ang)
                tip = QColor("#ffffff")
                tip.setAlpha(int(150 + 90 * phase))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tip)
                p.drawEllipse(QRectF(ex - tip_r, ey - tip_r,
                                    2 * tip_r, 2 * tip_r))
                p.setBrush(Qt.BrushStyle.NoBrush)
        # 三段式：上方「今日任务」/ 中间大百分比 / 下方「95 / 95 分」。
        # 用绝对高度的三个 QRectF，避免 adjust 叠加导致 hover 时互相重叠。
        cy = rect.center().y()
        top = QRectF(rect.left(), cy - 52, rect.width(), 24)
        mid = QRectF(rect.left(), cy - 25, rect.width(), 50)
        bottom = QRectF(rect.left(), cy + 27, rect.width(), 24)

        small = QFont(self.font())
        small.setPointSize(9)
        p.setFont(small)
        # hover 时不用浮层提示，直接把圆环内的小字换成可点击说明
        if self._hovered:
            p.setPen(QColor(c["primary"]))
            caption = self._refresh_caption
        else:
            p.setPen(QColor(c["text_sub"]))
            caption = self._caption
        p.drawText(top, Qt.AlignmentFlag.AlignCenter, caption)

        p.setPen(QColor(c["text"]))
        f = QFont(self.font())
        f.setPointSize(27 + int(round(2 * phase)))
        f.setBold(True)
        p.setFont(f)
        p.drawText(mid, Qt.AlignmentFlag.AlignCenter,
                   f"{int(round(self._value))}%")

        p.setPen(QColor(c["text_sub"]))
        p.setFont(small)
        p.drawText(bottom, Qt.AlignmentFlag.AlignCenter, self._score)
        p.end()


# ---------------------------------------------------------------- 圆环下状态条

class _StatusDot(QWidget):
    """状态标记：完成态是实心绿圆 + 白勾，其余是小圆点；运行中做呼吸。

    固定 18×18 画布，两种形态共用同一块区域，切换时布局不跳动。
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self._color = QColor("#7b8798")
        self._alpha = 1.0
        self._check = False

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def set_alpha(self, value: float) -> None:
        self._alpha = max(0.25, min(1.0, float(value)))
        self.update()

    def set_check(self, enabled: bool) -> None:
        """完成态画对勾圆章，其它状态画小圆点。"""
        self._check = bool(enabled)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = QColor(self._color)
        c.setAlpha(int(255 * self._alpha))
        if self._check:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawEllipse(QRectF(1, 1, 16, 16))
            white = QColor("#ffffff")
            white.setAlpha(int(255 * self._alpha))
            p.setPen(QPen(white, 2.0, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline([QPointF(5.4, 9.2), QPointF(8.0, 11.8),
                            QPointF(12.8, 6.6)])
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawEllipse(QRectF(5, 5, 8, 8))
        p.end()


class StatusChip(QWidget):
    """对齐插件版 popup.html 的状态行：圆点 + 文案 + 状态配色。

    这行显示**运行状态**：就绪灰、进行中蓝、全部完成「今日任务已完成」
    绿、出错红，运行中小圆点有呼吸感；不由任务完成度单独决定。
    """

    def __init__(self, lang: str = "zh", parent=None) -> None:
        super().__init__(parent)
        self._lang = lang
        self._kind = "ready"
        self._claim_hint = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addStretch(1)
        self._dot = _StatusDot(self)
        lay.addWidget(self._dot)
        self._label = QLabel(vm.tr(lang, "status.ready"))
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 插件版状态行是单行：长文案省略号收起，完整内容放到页面底部次要详情。
        # 不换行可避免 QLabel 的 heightForWidth 在 QHBoxLayout 里被压成一行高、
        # 两行文字互相重叠，也不会把窗口撑宽。
        self._label.setWordWrap(False)
        self._label.setMaximumWidth(340)
        lay.addWidget(self._label)
        lay.addStretch(1)
        # 呼吸交给 Qt 动画时钟：和全局动画同一帧率，不额外占一个 60ms
        # 定时器，也不会因事件循环忙而丢帧后把相位越拉越偏。
        self._pulse = QVariantAnimation(self)
        self._pulse.setDuration(1600)
        self._pulse.setLoopCount(-1)
        self._pulse.setStartValue(0.0)
        self._pulse.setEndValue(1.0)
        self._pulse.setEasingCurve(QEasingCurve.Type.Linear)
        self._pulse.valueChanged.connect(self._tick_pulse)
        self._styled_color = ""
        self.set_state("ready", vm.tr(lang, "status.ready"))

    def set_language(self, lang: str) -> None:
        self._lang = lang
        self.set_state(self._kind, vm.tr(lang, "status." + self._text_key))

    def kind(self) -> str:
        return self._kind

    def set_state(self, kind: str, text: str, text_key: str = "ready") -> None:
        kind = kind if kind in vm.STATUS_KINDS else "ready"
        self._kind = kind
        self._text_key = text_key
        self._claim_hint = False
        c = theme.current()
        # 完成态用纯绿（与任务行的勾、进度条同色），圆勾取代小圆点。
        color = (QColor(c["success"]) if kind == "done"
                 else QColor(c[vm.status_color_key(kind)]))
        self._dot.set_color(color.name())
        self._dot.set_check(kind == "done")
        fm = self._label.fontMetrics()
        raw = str(text or "")
        # 单行省略：保留前段语义，窗口固定宽度不参与 sizeHint 计算。
        elided = fm.elidedText(raw, Qt.TextElideMode.ElideRight, 340)
        self._label.setText(elided)
        row_h = max(fm.height() + 4, 24)
        self._label.setMinimumHeight(row_h)
        self._label.updateGeometry()
        self.setMinimumHeight(row_h)
        self.updateGeometry()
        # 截图里这行是绿色粗体大字，不再是 12px 的次要说明。
        # setStyleSheet 会触发 QSS 重解析与控件重绘；状态文案频繁刷新但
        # 颜色多半不变，只在颜色真的变化时才重设样式。
        if color.name() != self._styled_color:
            self._styled_color = color.name()
            self._label.setStyleSheet(
                f"color:{color.name()};font-size:15px;font-weight:700;"
                "background:transparent;")
        # 运行中呼吸；其它状态恒定
        running = self._pulse.state() == QAbstractAnimation.State.Running
        if kind == "busy":
            if not running:
                self._pulse.start()
        elif running:
            self._pulse.stop()
            self._dot.set_alpha(1.0)
        else:
            self._dot.set_alpha(1.0)

    def _tick_pulse(self, phase) -> None:
        # 0.55 ~ 1.0 之间缓慢呼吸，周期 1.6s；相位由动画时钟给出，
        # 暂停 / 恢复不会像计数器那样累积漂移。
        self._dot.set_alpha(0.55 + 0.45 * (0.5 + 0.5 * math.cos(
            2 * math.pi * float(phase))))

    def set_text(self, text: str) -> None:
        """由「同步 / 搜索 / 收尾 / 失败」等状态文案自动判色。"""
        self.set_state(vm.status_kind(text), text, "ready")

    def set_green_hint(self, text: str) -> None:
        """领取卡点击后：圆环下用绿色字提示，直到下一次同步/状态变化。"""
        self.set_state("done", text, "ready")
        self._claim_hint = True

    def set_from_progress(self, prog: dict, lang: str) -> None:
        """任务全部完成 → 绿色「今日任务已完成」；进行中/领取提示不被覆盖。"""
        if self._kind == "busy" or self._claim_hint:
            return
        if prog.get("complete"):
            self.set_state("done", vm.tr(lang, "status.all_done"), "all_done")
        elif self._kind != "done":
            self.set_state("ready", vm.tr(lang, "status.ready"), "ready")

    def set_busy(self, busy: bool, lang: str) -> None:
        if busy:
            self.set_state("busy", vm.tr(lang, "status.syncing"), "syncing")
        elif self._kind == "busy":
            self.set_state("ready", vm.tr(lang, "status.ready"), "ready")


# ---------------------------------------------------------------- iOS 风格开关

class Switch(QAbstractButton):
    """自绘开关，避免 QCheckBox::indicator 在各平台样式不一致。"""

    def __init__(self, checked: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._knob = 23.0 if checked else 3.0
        # 对齐插件版 iOS 开关过渡（桌面端 240ms）；减少动画时立即到位。
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_knob)
        self.toggled.connect(self._animate_knob)

    def _animate_knob(self, on: bool) -> None:
        target = 23.0 if on else 3.0
        self._anim.stop()
        self._anim.setStartValue(float(self._knob))
        self._anim.setEndValue(float(target))
        self._anim.setDuration(vm.SWITCH_ANIM_MS)
        self._anim.start()

    def _on_knob(self, value) -> None:
        self._knob = float(value)
        self.update()

    def paintEvent(self, _event) -> None:
        c = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        on = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["primary"] if on else c["scroll"]))
        p.drawRoundedRect(QRectF(1, 1, 44, 24), 12, 12)
        p.setBrush(QColor("#ffffff"))
        # blockSignals(True) 回填时不发 toggled，此时直接按真实状态绘制
        running = self._anim.state() == QAbstractAnimation.State.Running
        x = self._knob if running else (23.0 if on else 3.0)
        p.drawEllipse(QRectF(x, 3, 20, 20))
        p.end()

    def mouseReleaseEvent(self, event) -> None:
        # 不要调用 super：QAbstractButton.mouseReleaseEvent 会再次 click()
        # 触发一次 toggle，导致开关「按了等于没按」。
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self.isChecked())  # setChecked 自己会发 toggled


# ---------------------------------------------------------------- 分段选择

class Segmented(QWidget):
    """灰底容器 + 白色选中块（语言 / 主题 / 强度 / 日历视图）。"""

    changed = Signal(str)

    def __init__(self, options: Sequence[str], current: str = "", parent=None) -> None:
        super().__init__(parent)
        box = QFrame(self)
        box.setObjectName("segBox")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for text in options:
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            lay.addWidget(b)
            self._buttons[text] = b
            self._group.addButton(b)
            b.clicked.connect(lambda _ok=False, t=text: self.changed.emit(t))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(box)
        self.set_value(current or (options[0] if options else ""))

    def set_value(self, text: str) -> None:
        b = self._buttons.get(text)
        if b is None and self._buttons:
            b = next(iter(self._buttons.values()))
        if b:
            b.setChecked(True)

    def value(self) -> str:
        for text, b in self._buttons.items():
            if b.isChecked():
                return text
        return ""


# ---------------------------------------------------------------- 卡片容器

class Card(QFrame):
    """白色圆角卡；可选「编号 + 标题 + 副标题」头部。"""

    def __init__(self, parent=None, number: str = "", title: str = "",
                 subtitle: str = "", color: str = "", collapsible: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(16, 14, 16, 16)
        self._body.setSpacing(10)
        self._content = QWidget(self)
        self._content_lay = QVBoxLayout(self._content)
        self._content_lay.setContentsMargins(0, 0, 0, 0)
        self._content_lay.setSpacing(9)
        if number or title or subtitle:
            head = QHBoxLayout()
            head.setSpacing(9)
            if number:
                tag = QFrame()
                tag.setObjectName("numberTag")
                tag.setFixedSize(24, 24)
                tl = QHBoxLayout(tag)
                tl.setContentsMargins(0, 0, 0, 0)
                lab = QLabel(number)
                lab.setObjectName("numberTagText")
                lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
                tl.addWidget(lab)
                head.addWidget(tag)
                if color:
                    # Qt QSS 把 8 位 #RRGGBBAA 解析成 ARGB（#f59e0b22 会变成
                    # 深红而非淡橙），统一改用 rgba() 表达同色的淡底。
                    soft = QColor(color)
                    tag.setStyleSheet(
                        f"QFrame#numberTag {{ background: rgba({soft.red()}, "
                        f"{soft.green()}, {soft.blue()}, 0.13); "
                        f"border-radius: 6px; }}"
                        f"QLabel#numberTagText {{ color: {color}; font-size: 11px; font-weight: 700; }}")
            if title or subtitle:
                col = QVBoxLayout()
                col.setSpacing(1)
                if title:
                    t = QLabel(title)
                    t.setObjectName("cardTitle")
                    col.addWidget(t)
                if subtitle:
                    s = QLabel(subtitle)
                    s.setObjectName("tiny")
                    s.setWordWrap(True)
                    col.addWidget(s)
                head.addLayout(col, 1)
            if collapsible:
                self._chevron = QPushButton("⌄")
                self._chevron.setObjectName("icon")
                self._chevron.setFixedWidth(26)
                self._chevron.clicked.connect(self._toggle_body)
                head.addWidget(self._chevron)
            self._body.addLayout(head)
        self._body.addWidget(self._content, 1)

    def _toggle_body(self) -> None:
        self._content.setVisible(not self._content.isVisible())
        self._chevron.setText("⌄" if self._content.isVisible() else "›")

    def set_spacing(self, spacing: int) -> None:
        """收紧卡内各控件的纵向间距；只影响本张卡，不波及其它页面。"""
        self._body.setSpacing(spacing)
        self._content_lay.setSpacing(spacing)

    def add(self, widget) -> None:
        self._content_lay.addWidget(widget)

    def add_layout(self, layout) -> None:
        self._content_lay.addLayout(layout)


class StatCard(QFrame):
    """三项积分卡：大数字 + 小标签。

    ``clicked`` 只在 ``set_clickable(True)`` 后由左键触发，用于「可领取」卡：
    未登录 / 无可领取积分 / 同步或自动运行中 / 会话失效时闸门关闭，卡片连
    手型光标都没有，点击完全无动作（不弹提示、不打开浏览器）。
    """

    clicked = Signal()

    def __init__(self, label: str, parent=None, icon=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.setMinimumHeight(106)
        self._clickable = False
        self._base_label = label
        self._hover_label = ""
        self.setCursor(Qt.CursorShape.ArrowCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 12, 8, 12)
        lay.setSpacing(3)
        # 顶部彩色矢量图标（数据库 / 日历 / 礼物）；不传时留同样高度占位，
        # 保证三张卡严格等高。
        self._icon = QLabel()
        self._icon.setObjectName("statIcon")
        self._icon.setFixedHeight(28)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if icon is not None:
            self._icon.setPixmap(icon)
        lay.addWidget(self._icon)
        self._value = QLabel("--")
        self._value.setObjectName("statValue")
        f = QFont(self._value.font())
        f.setPointSize(19)
        f.setBold(True)
        self._value.setFont(f)
        self._value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label = QLabel(label)
        self._label.setObjectName("statLabel")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._value)
        lay.addWidget(self._label)
        lay.addStretch(1)

    def set_icon(self, icon) -> None:
        self._icon.setPixmap(icon)

    def set_clickable(self, enabled: bool) -> None:
        self._clickable = bool(enabled)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._clickable
                       else Qt.CursorShape.ArrowCursor)
        if not self._clickable:
            self._label.setText(self._base_label)

    def set_hover_label(self, text: str) -> None:
        """可点时鼠标移入显示的文案（「点击领取」）。"""
        self._hover_label = str(text or "")

    def is_clickable(self) -> bool:
        return bool(self._clickable)

    def enterEvent(self, event: QEvent) -> None:
        if self._clickable and self._hover_label:
            self._label.setText(self._hover_label)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._label.setText(self._base_label)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if (self._clickable
                and event.button() == Qt.MouseButton.LeftButton):
            self.clicked.emit()
        super().mousePressEvent(event)

    def set_value(self, text: str) -> None:
        self._value.setText(text)

    def set_label(self, text: str) -> None:
        self._base_label = text
        self._label.setText(text)


# ---------------------------------------------------------------- 任务行

class TaskRow(QFrame):
    """一条任务：绿色积分胶囊 + 名称 + 右侧圆形勾。

    完成态是浅绿底整行 + 实心绿圆白勾；未完成态用中性底 + 空心灰圈。
    ``numBadge`` 这个 objectName 是外部契约，保持不变。
    """

    def __init__(self, item: dict, parent=None) -> None:
        super().__init__(parent)
        done = bool(item["complete"])
        self.setObjectName("taskRowDone" if done else "taskRowPending")
        self.setFixedHeight(40)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(10)
        badge = QFrame()
        badge.setObjectName("numBadge")
        badge.setFixedHeight(22)
        badge.setMinimumWidth(38)
        bl = QHBoxLayout(badge)
        bl.setContentsMargins(6, 0, 6, 0)
        b = QLabel(f"+{item['points']}")
        b.setObjectName("numBadgeText")
        b.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(b)
        lay.addWidget(badge)

        name = QLabel(item["name"])
        name.setObjectName("taskName")
        name.setWordWrap(False)
        lay.addWidget(name, 1)

        from rewards_assistant.ui import home_icons
        colors = home_icons.icon_colors()
        mark = QLabel()
        mark.setFixedSize(20, 20)
        mark.setPixmap(home_icons.check_circle_pixmap(
            20, colors["check"] if done else colors["muted"],
            hollow=not done))
        mark.setScaledContents(True)
        lay.addWidget(mark)


class ProgressBar(QFrame):
    """按容器宽度比例自绘的细进度条（对齐插件版 --track / --success）。

    整条自绘、随 resize 自适应，100% 严格等于容器宽度，不产生溢出细线，
    并带 680ms ease-out 数值动画。
    """

    def __init__(self, percent: int = 0, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("progressBar")
        self.setFixedHeight(7)
        self.setMinimumWidth(40)
        self._target = float(max(0, min(100, int(percent))))
        self._display = float(self._target)
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

    def value(self) -> int:
        return int(round(self._target))

    def fill_width(self) -> int:
        """供离线测试断言：100% 一定等于容器宽度。"""
        return vm.progress_fill(int(round(self._display)), self.width())

    def set_value(self, percent: int, animate: bool = True) -> None:
        self._target = float(max(0, min(100, int(percent))))
        self._anim.stop()
        if not animate:
            self._display = self._target
            self.update()
            return
        self._anim.setStartValue(float(self._display))
        self._anim.setEndValue(self._target)
        self._anim.setDuration(vm.BAR_ANIM_MS)
        self._anim.start()

    def _on_anim(self, value) -> None:
        self._display = float(value)
        self.update()

    def paintEvent(self, _event) -> None:
        c = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["track"]))
        p.drawRoundedRect(rect, 3.5, 3.5)
        fill = vm.progress_fill(int(round(self._display)), self.width())
        if fill > 0:
            # 裁到填充宽度后重画同一圆角矩形：左端圆角、右端直边，无溢出
            p.setClipRect(QRectF(0, 0, fill, self.height()))
            p.setBrush(QColor(c["progress"]))
            p.drawRoundedRect(rect, 3.5, 3.5)
        p.end()


class GroupBlock(QWidget):
    """分组：粗体标题 + 右对齐分值 + 任务卡列表。

    截图里进度条只在「今日任务」卡头部出现一次，各分组不再重复铺条。
    """

    def __init__(self, group: dict, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(group["label"])
        title.setObjectName("groupTitle")
        head.addWidget(title)
        head.addStretch(1)
        score = QLabel(f"{group['earned']} / {group['total']} 分")
        score.setObjectName("groupScore")
        head.addWidget(score)
        lay.addLayout(head)
        for item in group["items"]:
            lay.addWidget(TaskRow(item))


# ---------------------------------------------------------------- 表单行

class Row(QWidget):
    """左标签 + 右控件；标签可换行（截图里有些标签是两行）。"""

    def __init__(self, label: str, control: QWidget, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lab = QLabel(label)
        lab.setWordWrap(True)
        lab.setStyleSheet("font-weight:600;font-size:13px;")
        lab.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay.addWidget(lab, 1)
        lay.addWidget(control)


class TimeChip(QFrame):
    """蓝色时间胶囊，带 × 删除。"""

    removed = Signal(str)

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("chip")
        self._text = text
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 3, 6, 3)
        lay.setSpacing(4)
        lab = QLabel(text)
        lab.setObjectName("chipText")
        lay.addWidget(lab)
        x = QPushButton("×")
        x.setObjectName("chipX")
        x.setFixedSize(16, 16)
        # 点 × 会立刻重建整排胶囊并销毁本按钮。若它持有焦点，Qt 会把焦点
        # 转给 tab 链上下一个控件，QScrollArea 随之自动滚动到那个控件（正好
        # 是下方「积分日历」区），表现为「删时间点却跳到日历页」。删除键
        # 不需要键盘焦点，直接不参与焦点链即可从根上避免跳转。
        x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        x.clicked.connect(lambda: self.removed.emit(self._text))
        lay.addWidget(x)


class DotsRow(QWidget):
    """卡片第三排：一排小圆点，实心=有积分，浅色=无积分（截图样式）。"""

    def __init__(self, dots: Sequence[bool], *, diameter: int = 7, gap: int = 6,
                 parent=None) -> None:
        super().__init__(parent)
        c = theme.current()
        self._dots = list(dots or [])
        self._d = diameter
        self._gap = gap
        self._on = QColor(c["primary"])
        # 空心点也要看得见：同色低透明度，而不是和底色几乎相同的浅蓝。
        self._off = QColor(c["primary"])
        self._off.setAlpha(70)
        self.setFixedHeight(diameter + 2)
        self.setFixedWidth(max(1, len(self._dots) * diameter
                               + max(0, len(self._dots) - 1) * gap))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = (self.height() - self._d) // 2
        for i, filled in enumerate(self._dots):
            painter.setBrush(self._on if filled else self._off)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(i * (self._d + self._gap), y, self._d, self._d)
        painter.end()


class CalendarCell(QFrame):
    """圆角矩形内三排：标签（W3 11/9-11/15）/ 蓝色粗体积分 / 一排圆点。

    ``compact`` 用于「日」视图的一排七个：字号与内边距等比缩小，但三排结构
    和截图里的周卡片完全一致。七列必须严格等宽，所以数字标签保留
    ``QSizePolicy.Ignored``（不撑宽列），改用 ``fit_value()`` 按标签**实际拿
    到的宽度**收字号——四位数（日视图不带千分位）、五位数（周月视图带千分位）
    都能完整显示，不会被 QLabel 把右边裁掉。
    """

    def __init__(self, cell: dict, compact: bool = False, parent=None) -> None:
        super().__init__(parent)
        c = theme.current()
        self.setObjectName("calCell")
        # 七列格子只有 40 多 px：左右各留 4px 而非 6px，多给数字 4px 余量。
        pad = 4 if compact else 12
        self.setFixedHeight(62 if compact else 88)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            "QFrame#calCell { background: %s; border: none; border-radius: %dpx; }"
            % (c["blue_chip"], 9 if compact else 12))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(pad, 7 if compact else 10, pad, 7 if compact else 10)
        lay.setSpacing(2 if compact else 4)

        label = QLabel(str(cell.get("label", "")))
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        label.setStyleSheet(
            "color:%s;font-size:%dpx;background:transparent;"
            % (c["blue_chip_text"], 9 if compact else 11))
        lay.addWidget(label)

        text = f"{int(cell.get('points') or 0):,}"
        if compact:
            text = str(int(cell.get('points') or 0))   # 七列格子不写千分位
        value = QLabel(text)
        value.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        value.setStyleSheet("color:%s;background:transparent;" % c["primary"])
        if compact:
            label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                QSizePolicy.Policy.Preferred)
            value.setSizePolicy(QSizePolicy.Policy.Ignored,
                                QSizePolicy.Policy.Preferred)
        lay.addWidget(value)

        self._compact = compact
        self._value = value
        self._value_text = text
        if compact:
            self._base_pt = 12 if len(text) < 4 else 10
            self._min_pt = 8
        else:
            self._base_pt = 20
            self._min_pt = 12
        self._last_fit_width = -1
        self._apply_value_font(self._base_pt)

        dots = DotsRow(cell.get("dots") or [True],
                       diameter=5 if compact else 7,
                       gap=4 if compact else 6)
        lay.addWidget(dots, alignment=Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(1) if not compact else None

    def _apply_value_font(self, pt: int) -> None:
        f = QFont(self._value.font())
        f.setBold(True)
        f.setPointSize(int(pt))
        self._value.setFont(f)

    def value_text(self) -> str:
        return self._value.text()

    def value_point_size(self) -> int:
        return self._value.font().pointSize()

    def _value_width(self) -> int:
        """返回标签实际宽度；控件已随父对象销毁时返回 -1，不抛 RuntimeError。

        ``CalendarCell`` 可能被外部变量或延迟回调持有，Qt 的 C++ 对象却已经
        ``deleteLater`` 掉了；此时任何 ``self._value.width()`` 都会抛
        ``RuntimeError: Internal C++ object already deleted``。
        """
        try:
            return self._value.width()
        except RuntimeError:
            return -1

    def value_fits(self) -> bool:
        """文字是否完整落在标签实际宽度内（即没有被裁切）。"""
        avail = self._value_width()
        if avail <= 1:
            return False
        try:
            fm = QFontMetrics(self._value.font())
        except RuntimeError:
            return False
        return fm.horizontalAdvance(self._value_text) <= avail

    def fit_value(self) -> int:
        """按标签拿到的真实宽度收字号，返回最终字号；不改列宽、不改文案。"""
        avail = self._value_width()
        if avail < 0:                          # 控件已销毁，直接退出
            return self._min_pt
        if avail <= 1:                         # 还没完成布局，等 resizeEvent
            return self.value_point_size()
        pt = self._base_pt
        while pt > self._min_pt:
            self._apply_value_font(pt)
            if QFontMetrics(self._value.font()).horizontalAdvance(
                    self._value_text) <= avail:
                return pt
            pt -= 1
        self._apply_value_font(self._min_pt)
        return self._min_pt

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        width = self._value_width()
        if width < 0:
            return
        if width != self._last_fit_width:      # 只在宽度真的变了时重算，避免抖动
            self._last_fit_width = width
            self.fit_value()


class CalendarNav(QWidget):
    """月份切换条：前后移动只允许落在「有积分的过往月份」上。

    可切换集合由 ``viewmodel.months_with_points`` 给出，主窗口据此把两端
    按钮禁用；完全没有积分的月份与未来月份根本不在序列里，因此不可能
    被切到。月视图本身就是全部有积分月份，此控件会隐藏。
    """

    prev_clicked = Signal()
    next_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.prev_btn = QPushButton("‹")
        self.next_btn = QPushButton("›")
        for b in (self.prev_btn, self.next_btn):
            b.setObjectName("calNavBtn")
            b.setFixedSize(30, 26)
        self.label = QLabel("")
        self.label.setObjectName("body")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.prev_btn)
        lay.addWidget(self.label, 1)
        lay.addWidget(self.next_btn)
        self.prev_btn.clicked.connect(self.prev_clicked.emit)
        self.next_btn.clicked.connect(self.next_clicked.emit)

    def set_state(self, label: str, can_prev: bool, can_next: bool) -> None:
        self.label.setText(label)
        self.prev_btn.setEnabled(bool(can_prev))
        self.next_btn.setEnabled(bool(can_next))


class CalendarGrid(QWidget):
    """积分日历：日=一排七个，周/月=一排一个；只显示有积分的时间。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(9)
        self._month_label = QLabel("")
        self._month_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._month_label.setStyleSheet("font-size:12px;color:" + theme.current()["text_sub"])
        self._lay.addWidget(self._month_label)
        self._grid_host = QWidget()
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(6)
        self._lay.addWidget(self._grid_host)
        # 「下面的图」改成卡片内第三排圆点，不再单独铺一行无意义的图例。
        self._summary = QLabel("")
        self._summary.setObjectName("tiny")
        self._summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lay.addWidget(self._summary)
        # 布局完成后按真实宽度补一次字号。timer 是本 grid 的子对象：grid 一销毁，
        # 连接与待执行回调一起消失，不会留下悬空闭包去访问已被 deleteLater
        # 的旧 CalendarCell。
        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.timeout.connect(self._refit_cells)
        self._cells_key = None

    def _refit_cells(self) -> None:
        """只遍历此刻仍挂在本 grid 上的格子；旧格子已不在 findChildren 里。"""
        for w in self.findChildren(CalendarCell):
            w.fit_value()

    def clear_grid(self) -> None:
        self._refit_timer.stop()
        self._cells_key = None
        clear_layout(self._grid)

    def set_cells(self, cells: Iterable[dict], title: str, summary: dict,
                  empty_text: str = "") -> None:
        cells = list(cells)
        # 每次同步都会刷新日历；内容没变时不要销毁重建整批 CalendarCell，
        # 否则既浪费控件/QSS 解析，又会在设置页看到一次明显的闪烁。
        # 主题与语言也进签名：这两者会改变格子配色与文案。
        key = (repr(cells), title, repr(summary), empty_text, theme.scheme())
        if key == self._cells_key:
            # 控件不重建，但窗口宽度可能变了，仍按真实宽度补一次字号。
            self._refit_timer.start(0)
            return
        self.clear_grid()
        self._cells_key = key
        unit = cells[0].get("unit", "day") if cells else "day"
        columns = 7 if unit == "day" else 1
        # 七列等宽时略收紧列间距，给四位数多留几像素；周 / 月单列保持原样。
        self._grid.setSpacing(5 if columns == 7 else 6)
        for i, cell in enumerate(cells):
            w = CalendarCell(cell, compact=(columns == 7))
            self._grid.addWidget(w, i // columns, i % columns)
        # 布局完成后再按真实宽度收一次字号：resizeEvent 之外多一道保险。
        # 连续切视图时只保留最后一次回调，不会累积旧格子的引用。
        self._refit_timer.start(0)
        if not cells:
            empty = QLabel(empty_text or "暂无积分记录")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setObjectName("tiny")
            self._grid.addWidget(empty, 0, 0, 1, columns)
        self._month_label.setText(title)
        self._summary.setText(
            f"{summary.get('avg_label', '日均')} {summary.get('avg', 0)} · "
            f"{summary.get('max_label', '最高')} {summary.get('max', 0)} · "
            f"{summary.get('active', 0)} {summary.get('unit_label', '天有积分')}")


