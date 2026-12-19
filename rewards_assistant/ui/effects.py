# -*- coding: utf-8 -*-
"""界面动效：入场淡入、逐项错开、主题切换淡入与生命周期保护。

按需求不再提供任何鼠标悬浮提示：界面上的说明一律用常驻只读文字呈现，
既没有自定义浮层，也不接管 / 拦截原生 tooltip。动画默认始终开启，
不再提供「减少动画」开关。

每次动画都把 ``QGraphicsOpacityEffect`` 与 ``QPropertyAnimation`` 挂在目标
控件上；结束（或被重建打断）时必须从控件上的登记表里摘掉，否则反复切页
会让动画对象随控件一直驻留，且上一轮的兜底回调可能误清新一轮的 effect。
"""
from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QTimer
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from rewards_assistant.ui import viewmodel as vm


# ---------------------------------------------------------------- 生命周期

def _animations_of(widget: QWidget) -> list:
    """控件上登记的入场动画；没有则返回空表（不写属性，避免制造引用）。"""
    return list(getattr(widget, "_hsa_anims", []) or [])


def _forget(widget: QWidget, anim: QPropertyAnimation) -> None:
    """动画结束后摘掉登记，让 Python / Qt 对象能被及时回收。"""
    try:
        anims = _animations_of(widget)
        if anim in anims:
            anims.remove(anim)
            widget._hsa_anims = anims        # type: ignore[attr-defined]
        if getattr(widget, "_hsa_fade", None) is anim:
            widget._hsa_fade = None          # type: ignore[attr-defined]
    except RuntimeError:
        pass


def stop_animations(root: QWidget) -> None:
    """重建界面前停掉旧控件上的入场动画。

    ``deleteLater()`` 之后，已排队 ``QTimer.singleShot(delay, anim.start)``
    仍会去启动一个 target 已失效的动画，Qt 会刷
    ``QPropertyAnimation::updateState (opacity): ... without target``。
    这里同时打上取消标记，让延迟回调直接返回。
    """
    try:
        widgets = [root] + root.findChildren(QWidget)
    except RuntimeError:
        return
    for w in widgets:
        try:
            anims = _animations_of(w)
            fade = getattr(w, "_hsa_fade", None)
            for anim in anims + ([fade] if fade is not None else []):
                if anim is None:
                    continue
                try:
                    anim.setProperty("hsaCancelled", True)
                    anim.stop()
                except RuntimeError:
                    pass
            if anims:
                w._hsa_anims = []            # type: ignore[attr-defined]
            if fade is not None:
                w._hsa_fade = None           # type: ignore[attr-defined]
        except RuntimeError:
            pass


def _safe_start(anim: QPropertyAnimation, target: QWidget):
    """延迟启动闭包：控件已销毁或动画已取消则不再启动。"""
    def _start():
        try:
            if bool(anim.property("hsaCancelled")) or anim.parent() is None:
                return
            target.isVisible()
            # eff 可能已随 setGraphicsEffect(None) 被销毁：此时 targetObject
            # 是悬空 wrapper，访问其属性会抛 RuntimeError，必须直接放弃。
            obj = anim.targetObject()
            if obj is None:
                return
            obj.opacity()
        except (RuntimeError, AttributeError):
            return
        anim.start()
    return _start


def _clear_fade(target: QWidget, anim: QPropertyAnimation) -> None:
    """停动画并清 effect；先停后清，否则 Qt 会打印 "without target" 警告。

    只清「本次动画自己装的 effect」：切页较快时，上一轮的兜底定时器可能
    在新一轮 stagger 之后才触发，若直接 setGraphicsEffect(None) 会把新
    effect 一起摘掉，新卡片将停在 0 透明度。
    """
    try:
        anim.setProperty("hsaCancelled", True)
        anim.stop()
        eff = anim.targetObject()
    except RuntimeError:
        eff = None
    try:
        if eff is None or target.graphicsEffect() is eff:
            target.setGraphicsEffect(None)
    except RuntimeError:
        pass
    _forget(target, anim)


def _fade_restore(target: QWidget, anim: QPropertyAnimation):
    """绑定当次控件与动画的结束回调，循环里不会串到后一个控件。"""
    def _restore():
        _clear_fade(target, anim)
    return _restore


def _make_fade(widget: QWidget, delay: int = 0) -> tuple[QGraphicsOpacityEffect, QPropertyAnimation]:
    """统一的淡入动画构造：曲线、时长与结束回收逻辑只写一份。

    ``delay`` 是错开入场的等待时间；兜底定时器必须覆盖「等待 + 动画」整段，
    否则会在延迟启动前就触发，把尚未开始的动画取消掉。
    """
    eff = QGraphicsOpacityEffect(widget)
    eff.setOpacity(0.0)
    widget.setGraphicsEffect(eff)
    anim = QPropertyAnimation(eff, b"opacity", widget)
    anim.setDuration(vm.TRANSITION_MS)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    restore = _fade_restore(widget, anim)
    anim.finished.connect(restore)
    # 兜底：页面在动画期间被重建，也不让控件停在 0 透明度。
    # 只登记一次回调：finished 与定时器都会走到同一个幂等 _restore。
    QTimer.singleShot(delay + vm.TRANSITION_MS + 150, restore)
    return eff, anim


# ---------------------------------------------------------------- 入场 / 淡入

def stagger_enter(widgets: Iterable[QWidget]) -> None:
    """对齐插件版 ``.enter``：260ms 淡入，逐项错开 85ms。动画始终开启。"""
    items = [w for w in widgets if w is not None]
    for i, w in enumerate(items):
        # 同一控件重复入场时先停掉旧动画并摘掉登记，避免 effect 叠加与
        # 动画对象堆积（旧动画 stop 后不会再触发 finished 回调）。
        for old in _animations_of(w):
            try:
                old.setProperty("hsaCancelled", True)
                old.stop()
            except RuntimeError:
                pass
            _forget(w, old)
        delay = vm.stagger_delay(i)
        _eff, anim = _make_fade(w, delay)
        if delay:
            QTimer.singleShot(delay, _safe_start(anim, w))
        else:
            anim.start()
        if not hasattr(w, "_hsa_anims"):
            w._hsa_anims = []               # type: ignore[attr-defined]
        w._hsa_anims.append(anim)           # type: ignore[attr-defined]


def fade_in(widget: QWidget) -> None:
    """主题 / 语言切换后的整页淡入（对齐 View Transition 的观感），始终开启。"""
    old = getattr(widget, "_hsa_fade", None)
    if old is not None:
        try:
            old.setProperty("hsaCancelled", True)
            old.stop()
        except RuntimeError:
            pass
    _eff, anim = _make_fade(widget)
    widget._hsa_fade = anim                 # type: ignore[attr-defined]
    anim.start()

