# -*- coding: utf-8 -*-
"""离屏导出未完成态主界面预览，与完成态 ``home.png`` 互为对照。

    python tools/render_home_pending.py

造一份 5% 进度、非默认账号的示例数据，用来核对波浪、圆环轨道、任务行
未完成态在真实运行态下的观感。全部离线：不启动浏览器、不读取用户数据
目录（每次用独立的临时 MS_REWARDS_HOME）。
"""
from __future__ import annotations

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
    "MS_REWARDS_HOME", tempfile.mkdtemp(prefix="hsa-pending-preview-"))
os.environ.setdefault("MS_REWARDS_INSTANCE", "khtao")

from PySide6.QtWidgets import QApplication  # noqa: E402

from rewards_assistant import config, instances  # noqa: E402
from rewards_assistant.config import Settings  # noqa: E402
from rewards_assistant.storage import Store  # noqa: E402
from rewards_assistant.ui.modern import theme  # noqa: E402
from rewards_assistant.ui.modern.main_window import ModernMainWindow  # noqa: E402

OUT = ROOT / "docs" / "previews"


def main() -> int:
    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    instances.ensure_current_meta()

    day = date.today().isoformat()
    store = Store()
    store.upsert_task(day, "pc_search", "今日 Bing 搜索", "搜索", 60, 5, False)
    for i, name in enumerate(("我附近即将举行的活动", "罗马历史节日氛围",
                              "环保成长")):
        store.upsert_task(day, f"daily{i}", name, "每日任务", 10, 0, False)
    store.upsert_task(day, "promo0", "完成此拼图", "更多活动", 5, 0, False)
    store.upsert_available(day, 6340, 2)
    store.save_page_points(day, {"today": 0, "claimable": 0})
    store.refresh_day(day)

    theme.set_scheme("light")
    app = QApplication.instance() or QApplication([])
    win = ModernMainWindow(settings=Settings(), store=store)
    win._login_ok = True
    win.home.set_login_badge(True)
    win.resize(392, 980)
    win.show()
    win.show_home()
    # 等入场动画把圆环 / 卡片 / 任务卡的透明度补满，否则截图只剩背景。
    time.sleep(1.3)
    for _ in range(10):
        app.processEvents()
    win.home.status_chip.set_state("done", "已同步积分")
    for _ in range(6):
        app.processEvents()

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "home_pending.png"
    win.grab().save(str(path))
    print(f"  {path.name}: 392x980, {path.stat().st_size:,} bytes")
    win.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
