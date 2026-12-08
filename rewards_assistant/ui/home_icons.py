# -*- coding: utf-8 -*-
"""主界面复刻用的矢量图标：全部 QPainter 实时绘制，不引用截图或位图素材。

每个函数返回带透明背景的 ``QPixmap``，尺寸由调用方给定；线条宽度随尺寸
等比缩放，32px 与 64px 都保持同样的视觉比例。配色取自当前主题字典，
切换浅色 / 深色后由 ``rebuild_ui()`` 重新生成。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap


def _canvas(size: int) -> tuple[QPixmap, QPainter, float]:
    """建立透明画布；``s`` 是相对 32px 基准的缩放系数。"""
    px = max(8, int(size))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    return pm, p, px / 32.0


def _finish(p: QPainter, pm: QPixmap) -> QPixmap:
    p.end()
    return pm


def _pen(color: str, width: float, *, cap=Qt.PenCapStyle.RoundCap) -> QPen:
    pen = QPen(QColor(color), width, Qt.PenStyle.SolidLine, cap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


# ---------------------------------------------------------------- 顶栏人形

def person_pixmap(size: int, color: str) -> QPixmap:
    """橙色线条人形：圆头 + 肩部弧线（登录状态胶囊左侧）。"""
    pm, p, s = _canvas(size)
    ink = _pen(color, 2.2 * s)
    p.setPen(ink)
    p.setBrush(Qt.BrushStyle.NoBrush)  # 线条图形不填充
    # 头
    p.drawEllipse(QRectF(11.2 * s, 5.0 * s, 9.6 * s, 9.6 * s))
    # 肩 / 身体：半圆弧，两端向内收
    p.drawArc(QRectF(5.6 * s, 16.0 * s, 20.8 * s, 15.0 * s),
              20 * 16, 140 * 16)
    return _finish(p, pm)


# ---------------------------------------------------------------- 三张积分卡

def database_pixmap(size: int, color: str) -> QPixmap:
    """三层圆柱（数据库）：可用积分。"""
    pm, p, s = _canvas(size)
    ink = _pen(color, 2.0 * s)
    p.setPen(ink)
    p.setBrush(Qt.BrushStyle.NoBrush)
    left, right = 5.0 * s, 27.0 * s
    w = right - left
    eh = 5.2 * s
    for i, top in enumerate((7.0 * s, 13.2 * s, 19.4 * s)):
        p.drawEllipse(QRectF(left, top, w, eh))
        if i < 2:
            p.drawLine(QPointF(left, top + eh / 2),
                       QPointF(left, top + eh / 2 + 6.2 * s))
            p.drawLine(QPointF(right, top + eh / 2),
                       QPointF(right, top + eh / 2 + 6.2 * s))
    # 中间层左壁弧线，让叠层更清楚
    p.drawArc(QRectF(left, 13.2 * s, w, eh), 180 * 16, 180 * 16)
    p.drawArc(QRectF(left, 19.4 * s, w, eh), 180 * 16, 180 * 16)
    return _finish(p, pm)


def calendar_pixmap(size: int, color: str) -> QPixmap:
    """日历：方框 + 两个挂环 + 内部点阵。"""
    pm, p, s = _canvas(size)
    ink = _pen(color, 2.0 * s)
    p.setPen(ink)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(4.5 * s, 7.0 * s, 23.0 * s, 21.0 * s),
                      3.0 * s, 3.0 * s)
    # 顶部分隔线
    p.drawLine(QPointF(4.5 * s, 13.0 * s), QPointF(27.5 * s, 13.0 * s))
    # 挂环
    for x in (10.0, 22.0):
        p.drawLine(QPointF(x * s, 3.8 * s), QPointF(x * s, 9.0 * s))
    # 内部 3×2 点
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    for row, y in enumerate((17.0, 22.5)):
        for col, x in enumerate((10.0, 16.0, 22.0)):
            if row == 1 and col == 2:
                continue
            p.drawEllipse(QRectF(x * s - 1.1 * s, y * s - 1.1 * s,
                                2.2 * s, 2.2 * s))
    return _finish(p, pm)


def gift_pixmap(size: int, color: str) -> QPixmap:
    """礼盒 + 蝴蝶结：可领取。"""
    pm, p, s = _canvas(size)
    ink = _pen(color, 2.0 * s)
    p.setPen(ink)
    p.setBrush(Qt.BrushStyle.NoBrush)
    # 盒身
    p.drawRoundedRect(QRectF(5.0 * s, 13.0 * s, 22.0 * s, 15.0 * s),
                      2.0 * s, 2.0 * s)
    # 盒盖
    p.drawRoundedRect(QRectF(3.6 * s, 9.5 * s, 24.8 * s, 5.0 * s),
                      1.6 * s, 1.6 * s)
    # 竖丝带
    p.drawLine(QPointF(16.0 * s, 9.5 * s), QPointF(16.0 * s, 28.0 * s))
    # 蝴蝶结：左右两个环
    p.drawEllipse(QRectF(9.0 * s, 4.0 * s, 7.0 * s, 6.0 * s))
    p.drawEllipse(QRectF(16.0 * s, 4.0 * s, 7.0 * s, 6.0 * s))
    return _finish(p, pm)


# ---------------------------------------------------------------- 任务卡

def clipboard_pixmap(size: int, color: str) -> QPixmap:
    """剪贴板 + 勾：今日任务卡标题左侧。"""
    pm, p, s = _canvas(size)
    ink = _pen(color, 2.0 * s)
    p.setPen(ink)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(6.0 * s, 7.0 * s, 20.0 * s, 22.0 * s),
                      2.6 * s, 2.6 * s)
    # 顶部夹子
    p.drawRoundedRect(QRectF(11.5 * s, 4.2 * s, 9.0 * s, 5.0 * s),
                      1.6 * s, 1.6 * s)
    # 勾
    p.drawPolyline([QPointF(10.5 * s, 17.5 * s),
                    QPointF(14.2 * s, 21.0 * s),
                    QPointF(21.5 * s, 13.0 * s)])
    return _finish(p, pm)


def check_circle_pixmap(size: int, color: str,
                        *, hollow: bool = False) -> QPixmap:
    """任务行右侧：实心绿圆 + 白勾；未完成态为空心灰圈。"""
    pm, p, s = _canvas(size)
    if hollow:
        p.setPen(_pen(color, 2.0 * s))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(2.4 * s, 2.4 * s, 27.2 * s, 27.2 * s))
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(1.0 * s, 1.0 * s, 30.0 * s, 30.0 * s))
        p.setPen(_pen("#ffffff", 2.8 * s))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline([QPointF(9.0 * s, 16.2 * s),
                        QPointF(14.0 * s, 21.0 * s),
                        QPointF(23.0 * s, 11.2 * s)])
    return _finish(p, pm)


def status_check_pixmap(size: int, color: str,
                        *, dot: bool = False) -> QPixmap:
    """圆环下状态行：完成态是实心圆 + 白勾，其余状态是小实心圆点。"""
    if dot:
        pm, p, s = _canvas(size)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        r = 4.2 * s
        c = 16.0 * s
        p.drawEllipse(QRectF(c - r, c - r, 2 * r, 2 * r))
        return _finish(p, pm)
    return check_circle_pixmap(size, color)


def icon_colors() -> dict:
    """主界面图标取色；每一项都随主题切换。

    延迟导入 theme：``modern/__init__`` 会先加载 main_window → widgets，
    顶层导入会在包初始化中途形成循环。
    """
    from rewards_assistant.ui import theme
    c = theme.current()
    return {
        "person": c.get("orange", "#f59e0b"),
        "database": c.get("hero_blue", c["primary"]),
        "calendar": c.get("hero_blue", c["primary"]),
        "gift": c.get("gift", "#f75abb"),
        "clipboard": c.get("hero_blue", c["primary"]),
        "check": c.get("success", c["green"]),
        "muted": c["text_muted"],
    }
