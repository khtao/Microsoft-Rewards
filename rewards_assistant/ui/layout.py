# -*- coding: utf-8 -*-
"""布局清理：界面里所有「重建一批控件」的路径共用这一份实现。

``QLayout.takeAt()`` 只把控件移出布局，QWidget 仍是父控件的子对象；只调
``deleteLater()`` 时，在事件循环真正删除它之前，旧控件会和新控件叠在一起
被画出来（设置页连续切强度档位时右列文字重影、日历切视图时格子重影都是
这个原因）。因此必须 ``hide()`` → ``setParent(None)`` → ``deleteLater()``，
并对嵌套布局递归处理。
"""
from __future__ import annotations


def clear_layout(layout) -> None:
    """移除布局里的全部控件与子布局，并立刻让旧控件脱离父级。"""
    if layout is None:
        return
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        w = item.widget()
        if w is not None:
            try:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            except RuntimeError:
                pass
        sub = item.layout()
        if sub is not None:
            clear_layout(sub)
