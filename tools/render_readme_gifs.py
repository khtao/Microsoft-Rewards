# -*- coding: utf-8 -*-
"""生成 README 并排展示的三张演示 GIF：亮色主题 / 暗色主题 / 运行过程。

    python -m pip install pillow
    python tools/render_readme_gifs.py

产物：``assets/light.gif`` / ``assets/dark.gif`` / ``assets/running.gif``。

三张都是 **392×760 的真实主窗口**（不是拉高的长截图），驱动页面自带的
QScrollArea 逐帧下移再上移，形成可读的纵向滚动，且都无限循环：

* ``light.gif`` —— 浅色主页与设置页，展示积分卡、任务分组、日历与精简设置；
* ``dark.gif``  —— 同一套界面在深色主题下的样子；
* ``running.gif`` —— 亮色主页里状态行与主按钮的连续变化：准备 → 正在自动
  完成任务（红色「停止自动运行」、圆环禁用）→ 同步数据 → 今日任务已完成。

全部离屏渲染、不联网、不启动浏览器、不写用户数据目录；临时数据目录由
``tempfile`` 生成，进程退出即弃。
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "MS_REWARDS_HOME", tempfile.mkdtemp(prefix="hsa-readme-gifs-"))

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402
from PIL import Image  # noqa: E402

from rewards_assistant.core.config import Settings  # noqa: E402
from rewards_assistant.core.storage import Store  # noqa: E402
from rewards_assistant.ui import theme  # noqa: E402
from rewards_assistant.ui.main_window import ModernMainWindow  # noqa: E402

ASSETS = ROOT / "assets"
W, H = 392, 760                 # ModernMainWindow 的正常窗口尺寸
SCROLL_STEPS = 7                # 单程滚动采样帧数（往返 = 2N-1 帧）
FADE_STEPS = 2                  # 场景之间的溶接帧数
COLORS = 96                     # GIF 每帧局部调色板颜色数
DURATION_MS = 160

IDLE = ("done", "今日任务已完成", False)
READY = ("busy", "准备就绪", False)
SYNCING = ("busy", "正在同步 Rewards 数据…", False)
RUNNING = ("running", "正在自动完成任务", True)
WAITING = ("busy", "正在等待下一轮", False)


def settle(app: QApplication, rounds: int = 4, wait_ms: int = 0) -> None:
    for _ in range(rounds):
        app.processEvents()
    if wait_ms:
        time.sleep(wait_ms / 1000.0)
        for _ in range(rounds):
            app.processEvents()


def to_pil(pixmap) -> Image.Image:
    img: QImage = pixmap.toImage()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    raw = bytes(buf.data())
    buf.close()
    return Image.open(io.BytesIO(raw)).convert("RGB")


def seed(store: Store, day: str) -> None:
    """示例数据：95/95 分完成态 + 若干有积分的日历格子。"""
    store.upsert_task(day, "pc_search", "今日 Bing 搜索", "搜索", 60, 60, True)
    for i, name in enumerate(("伦敦节日街景", "开普敦阳光海岸之旅", "环保成长")):
        store.upsert_task(day, f"daily{i}", name, "每日任务", 10, 10, True)
    store.upsert_task(day, "promo0", "完成此拼图", "更多活动", 5, 5, True)
    store.upsert_available(day, 27091, 2)
    store.save_page_points(day, {"today": 92, "claimable": 0})
    store.refresh_day(day)

    today = date.today()
    rows = [(f"{today:%Y-%m}-02", 120), (f"{today:%Y-%m}-03", 95),
            (f"{today:%Y-%m}-05", 210), (f"{today:%Y-%m}-09", 275),
            (f"{today:%Y-%m}-10", 130), (f"{today:%Y-%m}-11", 90),
            (f"{today:%Y-%m}-12", 180), (f"{today:%Y-%m}-13", 54),
            (f"{today:%Y-%m}-16", 66)]
    with store.tx() as conn:
        for d, pts in rows:
            conn.execute(
                "INSERT OR REPLACE INTO daily (day, points_earned) VALUES (?,?)",
                (d, pts))


def set_theme(app: QApplication, win: ModernMainWindow, scheme: str) -> None:
    """显式切换主题并等动画稳定，避免三张 GIF 互相污染配色。"""
    win.set_pref("ui_theme", "深色" if scheme == "dark" else "浅色")
    theme.set_scheme(scheme)
    settle(app, 10, 900)
    assert theme.scheme() == scheme, (scheme, theme.scheme())


def apply_state(win: ModernMainWindow, state) -> None:
    kind, text, running = state
    chip = win.home.status_chip
    chip.set_state(kind, text)
    # 圆环保持同步后的真实进度（95/95 分 = 100%），不人为改数值造成矛盾；
    # 运行态只体现在状态行文案与主按钮「运行 / 停止」的切换上。
    win.home.set_running(running)


def round_trip(page) -> list[int]:
    """从顶滚到底再滚回顶，首尾位置各只出现一次，循环时不会跳一下。"""
    vbar = page.findChild(QScrollArea).verticalScrollBar()
    top, bottom = vbar.minimum(), vbar.maximum()
    if bottom <= top:
        return [top] * SCROLL_STEPS
    down = [round(top + (bottom - top) * i / (SCROLL_STEPS - 1))
            for i in range(SCROLL_STEPS)]
    return down + list(reversed(down))[1:]


def capture(app: QApplication, win: ModernMainWindow, page, *,
            timeline=None) -> list[Image.Image]:
    """按 (滚动位置, 状态) 时间线逐帧抓窗口；设置页不套用主页面状态。"""
    if timeline is None:
        timeline = [(p, IDLE) for p in round_trip(page)]
    vbar = page.findChild(QScrollArea).verticalScrollBar()
    frames = []
    for value, state in timeline:
        vbar.setValue(value)
        if page is win.home:
            apply_state(win, state)
        settle(app, 3, 30)
        frames.append(to_pil(win.grab()))
    return frames


def fade(a: Image.Image, b: Image.Image) -> list[Image.Image]:
    return [Image.blend(a, b, (i + 1) / (FADE_STEPS + 1))
            for i in range(FADE_STEPS)]


def save(name: str, frames: list[Image.Image]) -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    path = ASSETS / name
    q = [f.quantize(colors=COLORS, method=Image.Quantize.MEDIANCUT,
                    dither=Image.Dither.NONE) for f in frames]
    q[0].save(str(path), save_all=True, append_images=q[1:],
              duration=DURATION_MS, loop=0, optimize=True, disposal=2)
    size = path.stat().st_size
    assert 20_000 < size < 8_000_000, (name, size)
    print(f"{name}: {len(q)} frames, {W}x{H}, {size:,} bytes")


def theme_gif(app: QApplication, win: ModernMainWindow, scheme: str,
              name: str) -> None:
    """亮色 / 暗色各一张：主页往返滚动 → 溶接到设置页往返滚动 → 溶接回首帧。"""
    set_theme(app, win, scheme)
    win.show_home()
    settle(app, 10, 1300)
    home = capture(app, win, win.home)

    win.show_settings()
    settle(app, 10, 1300)
    settings = capture(app, win, win.settings_page)

    frames = (home + fade(home[-1], settings[0]) + settings
              + fade(settings[-1], home[0]))
    save(name, frames)


def running_gif(app: QApplication, win: ModernMainWindow) -> None:
    """运行过程：状态行与主按钮按真实执行顺序切换，页面同时缓慢滚动。"""
    set_theme(app, win, "light")
    win.show_home()
    settle(app, 10, 1300)

    positions = round_trip(win.home)
    timeline = []
    for i, p in enumerate(positions):
        if i < 2:
            state = READY
        elif i < 7:
            state = RUNNING
        elif i < 9:
            state = WAITING
        elif i < 11:
            state = SYNCING
        else:
            state = IDLE
        timeline.append((p, state))
        # 关键状态重复一帧，红色停止按钮 / 完成态在缩略图里也停留得够久
        if i in (0, 4, 7, 10, len(positions) - 1):
            timeline.append((p, state))
    frames = capture(app, win, win.home, timeline=timeline)
    frames += fade(frames[-1], frames[0])     # 完成态溶接回准备态，无缝循环
    save("running.gif", frames)


def main() -> int:
    app = QApplication.instance() or QApplication([])
    theme.set_scheme("light")
    settings, store = Settings(), Store()
    settings.update({"ui_language": "中文", "ui_theme": "浅色"})
    seed(store, date.today().isoformat())

    win = ModernMainWindow(settings=settings, store=store)
    win._login_ok = True
    win.home.set_login_badge(True)
    win.setFixedWidth(W)
    win.resize(W, H)
    win.show()
    settle(app, 10, 1300)

    theme_gif(app, win, "light", "light.gif")
    theme_gif(app, win, "dark", "dark.gif")
    running_gif(app, win)
    win.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
