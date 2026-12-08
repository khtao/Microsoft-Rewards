# -*- coding: utf-8 -*-
"""生成 README 用的单张演示 GIF：正常窗口大小 + 纵向滚动 + 亮/暗合一。

    python tools/render_readme_gif.py

产物 ``assets/overview.gif``。每一帧都是 392×760 的真实主窗口（不是拉高的
长截图），通过驱动页面自带的 QScrollArea 逐帧下移/上移实现「动态滚动」；
同一个 GIF 里依次出现浅色主页 → 浅色设置页 → 深色设置页 → 深色主页 →
再溶接回浅色主页，状态行与主按钮也会在滚动中切换，展示运行状态的变化。

全部离屏渲染、不联网、不启动浏览器、不写用户数据目录。
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "MS_REWARDS_HOME", tempfile.mkdtemp(prefix="hsa-readme-gif-"))

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import (QApplication, QScrollArea)  # noqa: E402
from PIL import Image  # noqa: E402

from rewards_assistant.core.config import Settings  # noqa: E402
from rewards_assistant.core.storage import Store  # noqa: E402
from rewards_assistant.ui import theme  # noqa: E402
from rewards_assistant.ui.main_window import ModernMainWindow  # noqa: E402

OUT = ROOT / "assets" / "overview.gif"
W, H = 392, 760                 # ModernMainWindow 的默认窗口尺寸
SCROLL_STEPS = 9                # 每段滚动的采样帧数
FADE_STEPS = 2                  # 场景之间的溶接帧数
COLORS = 96                    # GIF 每帧局部调色板颜色数


def settle(app: QApplication, rounds: int = 4, wait_ms: int = 0) -> None:
    import time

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


# 滚动过程中圆环下的状态文案与主按钮状态：GIF 里能看到「运行/同步/完成」变化
STATES = (
    ("done", "今日任务已完成", False),
    ("busy", "正在同步 Rewards 数据…", False),
    ("running", "正在自动完成任务", True),
    ("busy", "正在等待下一轮", False),
    ("done", "今日任务已完成", False),
)


def apply_state(win: ModernMainWindow, index: int) -> None:
    kind, text, running = STATES[index % len(STATES)]
    chip = win.home.status_chip
    if kind == "done":
        chip.set_state("done", text)
    else:
        chip.set_state("busy", text)
    # 圆环保持同步后的真实进度（95/95 分 = 100%），不人为改数值造成矛盾；
    # 状态变化只体现在状态行文案与主按钮的「运行 / 停止」切换上。
    win.home.set_running(running)


def scroll_positions(page, reverse: bool = False) -> list[int]:
    scroll = page.findChild(QScrollArea)
    vbar = scroll.verticalScrollBar()
    top, bottom = vbar.minimum(), vbar.maximum()
    if bottom <= top:
        return [top] * SCROLL_STEPS
    step = (bottom - top) / (SCROLL_STEPS - 1)
    values = [round(top + step * i) for i in range(SCROLL_STEPS)]
    return list(reversed(values)) if reverse else values


def capture_scroll(app: QApplication, win: ModernMainWindow, page,
                   positions: list[int], state_offset: int) -> list[Image.Image]:
    scroll = page.findChild(QScrollArea)
    vbar = scroll.verticalScrollBar()
    frames = []
    for i, value in enumerate(positions):
        vbar.setValue(value)
        if page is win.home:
            apply_state(win, state_offset + i)
        settle(app, 3, 30)
        frames.append(to_pil(win.grab()))
    return frames


def fade(a: Image.Image, b: Image.Image) -> list[Image.Image]:
    return [Image.blend(a, b, (i + 1) / (FADE_STEPS + 1))
            for i in range(FADE_STEPS)]


def quantize(frames: list[Image.Image]) -> list[Image.Image]:
    return [f.quantize(colors=COLORS, method=Image.Quantize.MEDIANCUT,
                       dither=Image.Dither.NONE)
            for f in frames]


def build(app: QApplication, win: ModernMainWindow) -> list[Image.Image]:
    frames: list[Image.Image] = []

    # ① 浅色主页：从上往下滚
    win.show_home()
    settle(app, 10, 1300)
    light_home = capture_scroll(app, win, win.home,
                                scroll_positions(win.home), 0)
    frames += light_home

    # ② 溶接到浅色设置页
    win.show_settings()
    settle(app, 10, 1300)
    light_settings = capture_scroll(app, win, win.settings_page,
                                    scroll_positions(win.settings_page), 0)
    frames += fade(light_home[-1], light_settings[0])
    frames += light_settings

    # ③ 切到深色，设置页从下往上滚（同一页面同位置做一次色彩溶接）
    win.set_pref("ui_theme", "深色")
    settle(app, 10, 900)
    assert theme.scheme() == "dark"
    win.show_settings()
    settle(app, 10, 1300)
    dark_settings = capture_scroll(
        app, win, win.settings_page,
        scroll_positions(win.settings_page, reverse=True), 0)
    frames += fade(light_settings[-1], dark_settings[0])
    frames += dark_settings

    # ④ 溶接到深色主页，再从下往上滚
    win.show_home()
    settle(app, 10, 1300)
    dark_home = capture_scroll(app, win, win.home,
                               scroll_positions(win.home, reverse=True), 2)
    frames += fade(dark_settings[-1], dark_home[0])
    frames += dark_home

    # ⑤ 溶接回浅色主页，形成无缝循环
    win.set_pref("ui_theme", "浅色")
    settle(app, 10, 900)
    win.show_home()
    settle(app, 10, 1300)
    frames += fade(dark_home[-1], light_home[0])
    return frames


def main() -> int:
    app = QApplication.instance() or QApplication([])
    theme.set_scheme("light")
    settings, store = Settings(), Store()
    settings.update({"ui_language": "中文", "ui_theme": "浅色"})
    seed(store, date.today().isoformat())

    win = ModernMainWindow(settings=settings, store=store)
    win._login_ok = True
    win.home.set_login_badge(True)
    win.setFixedWidth(W)            # 保持产品正常窗口宽度
    win.resize(W, H)
    win.show()
    settle(app, 10, 1300)

    frames = quantize(build(app, win))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        str(OUT), save_all=True, append_images=frames[1:],
        duration=150, loop=0, optimize=True, disposal=2)
    win.close()
    size = OUT.stat().st_size
    print(f"{OUT.name}: {len(frames)} frames, {W}x{H}, {size:,} bytes")
    assert size > 20_000 and size < 8_000_000, size
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
