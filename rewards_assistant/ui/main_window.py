# -*- coding: utf-8 -*-
"""唯一界面：按截图复刻的单列窗口，直接驱动经典应用控制器。

架构
----
* ``Application``（``app.py``）是唯一的控制器：托盘、调度器、
  ``SyncWorker`` / ``ActivityWorker`` / ``SearchRunner``、``run_pending_tasks()``
  全部由它编排；
* 本模块是 ``Application.window``：实现控制器所需的窗口接口，并把主页 /
  设置页接到控制器上，不再有第二套同步或调度代码；
* 主页「自动完成任务」与托盘「自动完成未完成任务」最终都调用
  ``Application.run_pending_tasks()`` — **与经典界面完全同一份 Python 代码**：
  先同步官方状态 → 点击未完成活动卡片 → 未完成的电脑端拟人搜索 →
  整轮结束后统一同步一次核验。两个阶段由 ``ActivityWorker`` 在**同一个
  Edge** 内完成（把 context/page 注入 ``api.run_human_search``），不再
  关掉浏览器后重新打开；只有「没有活动卡片、只跑搜索」时才由
  ``SearchRunner`` 独立启动一次浏览器；
* 设置项直接写入经典控制器读取的 ``Settings`` 键（见 ``viewmodel.CLASSIC_BINDING``），
  不再是纯展示的假偏好。

合规：自动搜索 / 点击活动卡属于仓库自带的实验性功能，Microsoft Rewards 条款
要求奖励搜索由用户本人手动进行；使用前请阅读 README 的「合规与使用风险」。
"""
from __future__ import annotations

import re
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional, Tuple

from PySide6.QtCore import QEvent, QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QFontMetrics, QIcon,
                           QPainter, QPainterPath, QPalette)
from PySide6.QtWidgets import (
    QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout,
    QWidget,
)

from rewards_assistant.core import debug_log, instances
from rewards_assistant.core.auth import AuthManager
from rewards_assistant.automation.browser import browser_error_hint
from rewards_assistant.core.config import (APP_VERSION, Settings, data_dir,
                       instance_id, instance_label, normalize_run_times, window_title)
from rewards_assistant.core.notifier import Notifier
from rewards_assistant.core.pending import planned_rounds
from rewards_assistant.core.session import ALLOWED_PATHS, default_fetcher, redact
from rewards_assistant.core.storage import Store, day_str
from rewards_assistant.core.sync import sync_once
from rewards_assistant.ui.legacy import QuickPanel, SearchPanel, SearchRunner
from rewards_assistant.ui.icons import gear_pixmap, login_badge_pixmap
from rewards_assistant.ui.login_dialog import LoginDialog
from rewards_assistant.ui import home_icons
from rewards_assistant.ui import effects, theme, viewmodel as vm
from rewards_assistant.ui.account_page import AccountPage, account_avatar
from rewards_assistant.ui.viewmodel import (calendar_days, calendar_months,
                        calendar_summary, calendar_week, group_tasks,
                        month_total, months_with_points, points_text,
                        progress_of, resolve_language, settings_values, tr)
from rewards_assistant.ui.widgets import (CalendarGrid, CalendarNav, Card, GroupBlock, ProgressBar,
                      RingProgress, Row, Segmented, StatCard, StatusChip,
                      Switch, TimeChip)


# 顶部栏统一行高：品牌图标 / 标题 / 登录状态 / 齿轮严格等高，字号统一 16px。
# 登录状态奖章与左侧品牌图标同为 32×32。
TOPBAR_ROW_H = 32

# 导出的日志包 / 关键页面包都带 YYYYmmdd_HHMMSS 后缀，避免多次导出互相覆盖。
_EXPORT_STAMP_RE = re.compile(r"_\d{8}_\d{6}$")


def timestamped_zip_name(stem: str, now: Optional[datetime] = None) -> str:
    """默认导出名：``run-log_20261124_153012.zip``。"""
    now = now or datetime.now()
    return f"{stem}_{now:%Y%m%d_%H%M%S}.zip"


def ensure_timestamped_zip(path: str, now: Optional[datetime] = None) -> str:
    """用户在保存对话框里改了名字也补上时间戳；已有合法后缀则原样保留。"""
    p = Path(path)
    stem = p.stem
    if _EXPORT_STAMP_RE.search(stem):
        return str(p)
    now = now or datetime.now()
    suffix = p.suffix.lower() if p.suffix.lower() in (".zip",) else ".zip"
    return str(p.with_name(f"{stem}_{now:%Y%m%d_%H%M%S}{suffix}"))


def should_hide_in_tray(controller) -> bool:
    """关闭窗口时是否仅隐藏到托盘。

    必须同时满足：托盘运行开着、且托盘图标真的建起来了。托盘运行关闭
    （或系统托盘尚不可用）时返回 False，调用方会 accept 关闭并退出进程。
    """
    return bool(controller is not None and controller.tray_enabled()
                and controller.tray is not None)


def _clear_layout(layout) -> None:
    """移除布局里的控件并立刻脱离父级，避免 deleteLater 排队期间仍被绘制。

    ``QLayout.takeAt()`` 只把控件移出布局，QWidget 仍是父控件的子对象；只调
    ``deleteLater()`` 时，在事件循环真正删除它之前，旧控件会和新控件叠在
    一起被画出来（设置页连续切强度档位时右列文字重影就是这个原因）。
    """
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
            _clear_layout(sub)


# ---------------------------------------------------------------- 后台线程

class SyncRunner(QThread):
    """无控制器时的预览模式只读同步；正常启动一律走控制器的 SyncWorker。"""

    progress = Signal(str)
    ok = Signal(dict)
    fail = Signal(str)

    def __init__(self, store, day: str, parent=None) -> None:
        super().__init__(parent)
        self.store, self.day = store, day

    def run(self) -> None:
        try:
            out = sync_once(self.store, day=self.day, force=True,
                            progress=self.progress.emit)
            if out.get("ok"):
                self.ok.emit(out)
            else:
                self.fail.emit(out.get("message", "同步未完成"))
        except Exception as exc:
            self.fail.emit(redact(str(exc))[:220])
        finally:
            try:
                self.store.close_thread_connection()
            except Exception:
                pass


class CaptureRunner(QThread):
    """按需只读取两页 HTML 并打包；绝不抓取白名单之外的地址。"""

    done = Signal(str)
    fail = Signal(str)

    def __init__(self, target: Path, parent=None) -> None:
        super().__init__(parent)
        self.target = target

    def run(self) -> None:
        try:
            pages = default_fetcher().fetch_many(ALLOWED_PATHS)
            notes = ["只读抓取的页面源码。可能含账户信息，请勿公开分享。",
                     f"导出时间：{datetime.now():%Y-%m-%d %H:%M:%S}"]
            entries: List[Tuple[str, str]] = []
            usable_count = 0
            for path in ALLOWED_PATHS:
                r = pages.get(path)
                name = path.strip("/").replace("/", "_") + ".html"
                if r is None:
                    text = f"<!-- 本次未返回 {path} 的结果，未生成页面源码。 -->"
                    state = "未返回结果"
                elif r.html:
                    text = r.html
                    if r.usable:
                        usable_count += 1
                        state = f"HTTP {r.status or '-'} · 已登录可用 · {len(r.html)} 字节"
                    else:
                        # 保留原始返回内容供诊断，但不把它伪装成正常的已登录页。
                        why = "识别为登录页 / 公开页" if r.signin_page else (
                            r.error or f"状态 {r.kind}")
                        state = (f"HTTP {r.status or '-'} · 未读到可用内容"
                                 f"（{redact(str(why))[:80]}）· {len(r.html)} 字节")
                else:
                    why = redact(str(r.error or r.kind or "空响应"))[:80]
                    text = (f"<!-- {path} 本次未读到页面源码：{why}；"
                            f"不伪造内容，仅保留此说明。 -->")
                    state = f"HTTP {r.status or '-'} · 空内容 · {why}"
                entries.append((name, text))
                notes.append(f"  {path} → {name}  [{state}]")
            notes.insert(1, (f"本次写入 {len(entries)} 个页面条目，"
                             f"其中 {usable_count} 个是已登录可用页面。"))
            notes.append("")
            notes.append("不可用或空内容的页面只保留原始返回/说明，不参与积分与任务解析；")
            notes.append("若「已登录可用页面」少于 2，请先在「登录」里重新登录后再导出。")
            with zipfile.ZipFile(self.target, "w", zipfile.ZIP_DEFLATED) as z:
                for name, text in entries:
                    z.writestr(name, text)
                z.writestr("README.txt", "\n".join(notes) + "\n")
            self.done.emit(str(self.target))
            debug_log.debug("capture", "关键页面 zip 已生成",
                            target=str(self.target), pages=usable_count)
        except Exception as exc:
            debug_log.error("capture", "关键页面抓取/打包失败", exc=exc,
                            target=str(self.target))
            self.fail.emit(redact(str(exc))[:220])


# ---------------------------------------------------------------- 主页

class HomePage(QWidget):
    """截图 1：顶部栏、圆环、三张积分卡、主按钮、今日任务卡。"""

    # 「可领取」卡请求打开官网领取页；是否真的可领取由控制器再判一次。
    claim_requested = Signal()

    def __init__(self, app) -> None:
        super().__init__()
        self.app = app
        self._lang = app.lang
        self._icons = home_icons.icon_colors()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        lay = QVBoxLayout(content)
        # 主页整体收紧纵向留白：控件之间更紧凑，底部说明固定在页面末端。
        lay.setContentsMargins(14, 8, 14, 10)
        lay.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(6)
        top.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        # 左上角显示**当前账号**的头像与昵称：每个账号（包括默认账号）都
        # 用自己的身份露面，不再统一挂应用品牌图标和固定标题。
        self.logo = QLabel()
        self.logo.setObjectName("brandIcon")
        self.logo.setFixedSize(TOPBAR_ROW_H, TOPBAR_ROW_H)
        self.logo.setScaledContents(True)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.logo)
        self.title = QLabel()
        self.title.setObjectName("topTitle")
        self.title.setFixedHeight(TOPBAR_ROW_H)
        self.title.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.title)
        self.refresh_account_identity()
        top.addStretch(1)
        self.login_badge = QPushButton(tr(self._lang, "unknown"))
        self.login_badge.setObjectName("topAction")
        # pill 属性只加在登录状态上：齿轮仍是裸图标按钮，两者共用同一行高。
        self.login_badge.setProperty("pill", True)
        self.login_badge.setFixedHeight(TOPBAR_ROW_H)
        self.login_badge.setIconSize(QSize(TOPBAR_ROW_H, TOPBAR_ROW_H))
        # 与标题同一套字体（16px / 700）；胶囊内是橙色线条人形，文字单独着色
        self.login_badge.setFont(self.title.font())
        self._style_login_badge(None)
        self.login_badge.clicked.connect(app.open_login)
        top.addWidget(self.login_badge)
        gear = QPushButton()
        gear.setObjectName("topAction")
        gear.setFixedHeight(TOPBAR_ROW_H)
        gear.setIcon(QIcon(gear_pixmap(TOPBAR_ROW_H, theme.current()["text_sub"])))
        gear.setIconSize(QSize(TOPBAR_ROW_H, TOPBAR_ROW_H))
        gear.setAccessibleName(tr(self._lang, "settings"))
        gear.clicked.connect(app.show_settings)
        top.addWidget(gear)
        lay.addLayout(top)

        center = QHBoxLayout()
        center.addStretch(1)
        self.ring = RingProgress()
        self.ring.set_refresh_caption(tr(self._lang, "ring_refresh"))
        self.ring.clicked.connect(self._on_refresh_clicked)
        center.addWidget(self.ring)
        center.addStretch(1)
        lay.addLayout(center)
        # 对齐插件版 popup.html 的状态行：圆点 + 运行状态文案，
        # 不再是「待完成也显示绿色」的固定标签。
        self.status_chip = StatusChip(self._lang)
        lay.addWidget(self.status_chip)

        cards = QHBoxLayout()
        cards.setSpacing(6)
        ic = self._icons
        self.card_available = StatCard(
            tr(self._lang, "available"),
            icon=home_icons.database_pixmap(28, ic["database"]))
        self.card_today = StatCard(
            tr(self._lang, "today"),
            icon=home_icons.calendar_pixmap(28, ic["calendar"]))
        self.card_claimable = StatCard(
            tr(self._lang, "claimable"),
            icon=home_icons.gift_pixmap(28, ic["gift"]))
        self.card_claimable.set_hover_label(tr(self._lang, "claim_hover"))
        self.card_claimable.clicked.connect(self.claim_requested.emit)
        for c in (self.card_available, self.card_today, self.card_claimable):
            cards.addWidget(c, 1)
        lay.addLayout(cards)

        # 主按钮：空闲 = 自动完成任务（经典入口）；运行期 = 停止自动运行。
        # 用单一槽按模式分发，避免重复 connect 造成一次点击触发两次动作。
        self.primary = QPushButton("▶  " + tr(self._lang, "sync"))
        self.primary.setObjectName("primary")
        self._running = False
        self._stopping = False
        self._sync_busy = False
        self.primary.clicked.connect(self._on_primary_clicked)
        self._apply_primary_style()
        lay.addWidget(self.primary)

        self.task_card = Card()
        # 主页任务卡单独收紧：卡内头部 / 进度条 / 分组之间的留白减半，
        # 设置页仍用 Card 的默认间距。
        self.task_card.set_spacing(5)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.task_icon = QLabel()
        self.task_icon.setFixedSize(26, 26)
        self.task_icon.setPixmap(
            home_icons.clipboard_pixmap(26, ic["clipboard"]))
        self.task_icon.setScaledContents(True)
        head.addWidget(self.task_icon)
        self.task_title = QLabel(tr(self._lang, "today_tasks"))
        self.task_title.setObjectName("cardTitle")
        head.addWidget(self.task_title)
        head.addStretch(1)
        # 右侧浅绿胶囊「100% · 95 / 95 分」；「刷新」仍只由中央圆环承担。
        self.task_score_chip = QLabel("")
        self.task_score_chip.setObjectName("pillGreen")
        head.addWidget(self.task_score_chip)
        self.task_card.add_layout(head)
        # 整张任务卡一条绿色进度条，各分组不再重复铺条。
        self.hero_bar = ProgressBar(0)
        self.hero_bar.setFixedHeight(10)
        self.task_card.add(self.hero_bar)
        self.groups_host = QWidget()
        self.groups_lay = QVBoxLayout(self.groups_host)
        self.groups_lay.setContentsMargins(0, 0, 0, 0)
        self.groups_lay.setSpacing(7)
        self.task_card.add(self.groups_host)
        lay.addWidget(self.task_card)

        self.status = QLabel("")
        self.status.setObjectName("tiny")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.status)
        lay.addStretch(1)
        # 「数据以官网为准」固定在整个内容区的最下面：内容不足一屏时贴底，
        # 任务较多需要滚动时则出现在列表末尾，不再夹在主按钮和任务卡之间。
        self.note = QLabel(tr(self._lang, "readonly_note"))
        self.note.setObjectName("tiny")
        self.note.setWordWrap(True)
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.note)
        scroll.setWidget(content)
        # viewport 默认会用 palette 底色自填，盖住 HomePage 自绘的波浪；
        # 单独标记成透明，背景就固定在窗口上而不随内容滚动。
        scroll.viewport().setObjectName("homeViewport")
        outer.addWidget(scroll)

        # 按需求不再有任何鼠标悬浮提示：说明一律用页面上的常驻文字呈现。
        self._enter_widgets = [self.ring, self.card_available, self.card_today,
                               self.card_claimable, self.primary, self.task_card]

    def enter_widgets(self):
        return list(getattr(self, "_enter_widgets", []))

    def refresh_account_identity(self) -> None:
        """头像与昵称取自当前账号的 instance.json；改名 / 换图标后即时生效。"""
        icon, color = instances.account_appearance(instance_id())
        self.logo.setPixmap(account_avatar(icon, color, TOPBAR_ROW_H))
        name = instance_label()
        self.title.setText(self.title.fontMetrics().elidedText(
            name, Qt.TextElideMode.ElideRight, 150))

    def paintEvent(self, _event) -> None:
        """固定在窗口上的淡蓝波浪，不随任务列表滚动。

        只画背景，所有卡片 / 文字都叠在它上面；透明度刻意压低，深色
        主题下也不会把正文对比度吃掉。
        """
        c = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(c["window"]))
        w, h = self.width(), self.height()
        upper = QColor(c["wave"])
        upper.setAlpha(205)
        upper_path = QPainterPath()
        upper_path.moveTo(0, 0.075 * h)
        upper_path.cubicTo(0.30 * w, -0.02 * h, 0.68 * w, 0.20 * h,
                           w, 0.09 * h)
        upper_path.lineTo(w, 0)
        upper_path.lineTo(0, 0)
        upper_path.closeSubpath()
        p.fillPath(upper_path, QBrush(upper))

        lower = QColor(c["wave"])
        lower.setAlpha(120)
        lower_path = QPainterPath()
        lower_path.moveTo(0, 0.30 * h)
        lower_path.cubicTo(0.34 * w, 0.18 * h, 0.66 * w, 0.46 * h,
                           w, 0.28 * h)
        lower_path.lineTo(w, h)
        lower_path.lineTo(0, h)
        lower_path.closeSubpath()
        p.fillPath(lower_path, QBrush(lower))
        p.end()

    def _on_refresh_clicked(self) -> None:
        """圆环 / 顶部放大镜共用：运行期与同步期一律拒绝，防止误操作。"""
        if self._running or self._sync_busy or not self.ring.isEnabled():
            return
        self.app.sync_now()

    def _apply_primary_style(self) -> None:
        """运行期主按钮切到红色（停止态），空闲期恢复蓝色。"""
        danger = "true" if self._running else "false"
        if self.primary.property("danger") != danger:
            self.primary.setProperty("danger", danger)
            style = self.primary.style()
            style.unpolish(self.primary)
            style.polish(self.primary)
        self.primary.update()

    def _on_primary_clicked(self) -> None:
        """运行期唯一动作是停止；空闲期启动自动完成（与托盘同一分发逻辑）。"""
        if self._running:
            self.app.stop_running()
        else:
            self.app.primary_clicked()

    def _primary_text(self, lang: str) -> str:
        if self._stopping:
            return "■  " + tr(lang, "stopping")
        if self._running:
            return "■  " + tr(lang, "stop_run")
        return "▶  " + tr(lang, "sync")

    def set_running(self, running: bool, stopping: bool = False) -> None:
        """自动运行期间：主按钮变「停止」，同步入口全部禁用，防止误操作。"""
        self._running = bool(running)
        self._stopping = bool(stopping) and self._running
        self.primary.setText(self._primary_text(self.app.lang))
        self._apply_primary_style()
        # 停止请求发出后立刻禁用按钮，避免连点造成重复停止/误触。
        self.primary.setEnabled(not self._stopping and not self._sync_busy)
        self.ring.setEnabled(not self._running and not self._sync_busy)
        # self.logo 是纯展示品牌图标（QLabel），不是刷新入口，无需禁用。

    def set_busy(self, busy: bool) -> None:
        """同步进行中：禁用主按钮与刷新入口；运行期主按钮仍可点（作为停止）。"""
        self._sync_busy = bool(busy)
        self._apply_primary_style()
        self.primary.setEnabled(not self._sync_busy and not self._stopping)
        self.ring.setEnabled(not self._sync_busy and not self._running)

    def set_language(self, lang: str) -> None:
        self.refresh_account_identity()   # 账户名不跟随界面语言变化
        self.card_available.set_label(tr(lang, "available"))
        self.card_today.set_label(tr(lang, "today"))
        self.card_claimable.set_label(tr(lang, "claimable"))
        self.card_claimable.set_hover_label(tr(lang, "claim_hover"))
        self.primary.setText(self._primary_text(lang))
        self.note.setText(tr(lang, "readonly_note"))
        self.task_title.setText(tr(lang, "today_tasks"))
        self.ring.set_caption(tr(lang, "today_tasks"))
        self.ring.set_refresh_caption(tr(lang, "ring_refresh"))
        self.status_chip.set_language(lang)

    def _style_login_badge(self, ok: Optional[bool]) -> None:
        """只有文字变色：已登录金色、未登录红色、未检测中性；图标按状态/主题切换。

        奖章是 QPainter 复刻的矢量造型（不是 emoji，也不是贴在按钮上的截图），
        自带配色，不受 styleSheet 的 color 影响。
        """
        c = theme.current()
        state = "unknown" if ok is None else ("signed_in" if ok else "signed_out")
        color = (c.get("gold", c["orange"]) if ok is True else
                 c["warn"] if ok is False else c["text_sub"])
        # variant="person"：胶囊里是橙色线条人形；奖章造型仍保留在
        # login_badge_pixmap 的默认分支，供其它入口与回归断言使用。
        self.login_badge.setIcon(QIcon(login_badge_pixmap(
            TOPBAR_ROW_H, state, theme.scheme(), variant="person")))
        # 只写 color：胶囊的白底 / 细边 / 全圆角由 QSS 提供，避免内联
        # 样式覆盖 hover 与深色主题。gold / warn 仍在这里单独着色。
        self.login_badge.setStyleSheet(
            f"color:{color};font-size:16px;font-weight:700;")

    def set_login_badge(self, ok: Optional[bool]) -> None:
        key = "unknown" if ok is None else ("signed_in" if ok else "signed_out")
        self.login_badge.setText(tr(self.app.lang, key))
        self._style_login_badge(ok)

    def set_claim_available(self, available: bool) -> None:
        """只有控制器确认「此刻确实能领取」才让这张卡响应点击。"""
        self.card_claimable.set_clickable(bool(available))

    def set_claim_opening(self) -> None:
        """点击「可领取」后，圆环下状态行显示绿色提示。"""
        self.status_chip.set_green_hint(tr(self._lang, "claim_opening"))

    def update_data(self, points: dict, tasks: list, prog: dict) -> None:
        self.card_available.set_value(points_text(points.get("available")))
        self.card_today.set_value(points_text(points.get("today")))
        self.card_claimable.set_value(points_text(points.get("claimable")))
        self.ring.set_value(prog["percent"], animate=True)
        self.ring.set_score(f"{prog['earned']} / {prog['total']} 分")
        self.status_chip.set_from_progress(prog, self._lang)
        self.task_score_chip.setText(
            f"{prog['percent']}% · {prog['earned']} / {prog['total']} 分")
        self.hero_bar.set_value(prog["percent"], animate=True)
        _clear_layout(self.groups_lay)
        groups = group_tasks(tasks)
        for group in groups:
            self.groups_lay.addWidget(GroupBlock(group))
        if not groups:
            empty = QLabel(tr(self.app.lang, "empty_tasks"))
            empty.setObjectName("muted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.groups_lay.addWidget(empty)

    def set_status(self, text: str) -> None:
        """主状态行单行显示；过长文案的全文放到页面底部次要详情。"""
        clean = text or tr(self._lang, "status.ready")
        self.status_chip.set_text(clean)
        self.status.setText(clean if len(clean) > 24 else "")

    def set_detail(self, text: str) -> None:
        """次要详情（导出路径、抓取结果等），不抢占主状态行。"""
        self.status.setText(text)


# ---------------------------------------------------------------- 设置页

class SettingsPage(QWidget):
    """精简设置：6 张统一 Card + 工具行。

    * 「一般不会改 / 不推荐改」的项由 ``vm.defaults_patch()`` 一次写成推荐默认，
      不再显示控件；
    * 可统一管理的合并成一个控件，一次写齐一组经典 ``Settings`` 键
      （自动刷新 / 任务提醒 / 后台与通知）；
    * 每个可见控件仍通过 ``vm.pref_to_settings`` 真实生效。
    """

    def __init__(self, app) -> None:
        super().__init__()
        self.app = app
        v = app.prefs
        lang = app.lang
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(14, 10, 14, 22)
        lay.setSpacing(12)

        top = QHBoxLayout()
        back = QPushButton("‹")
        back.setObjectName("icon")
        back.setFixedWidth(30)
        back.clicked.connect(app.show_home)
        top.addWidget(back)
        t = QLabel(tr(lang, "settings"))
        t.setStyleSheet("font-size:17px;font-weight:700;")
        top.addWidget(t)
        top.addStretch(1)
        lay.addLayout(top)

        def add_row(card, label, control):
            """设置页不使用悬浮提示：标签自解释，默认值统一写在下方只读区。"""
            r = Row(label, control)
            card.add(r)
            return r

        # 01 外观（标签自解释，不挂提示）
        c1 = Card(number="01", title=tr(lang, "appearance"),
                  color=theme.current()["purple"])
        self.lang_seg = Segmented(["中文", "English", "跟随系统"], v["ui_language"])
        add_row(c1, tr(lang, "language"), self.lang_seg)
        self.theme_seg = Segmented(["浅色", "深色", "跟随系统"], v["ui_theme"])
        add_row(c1, tr(lang, "theme"), self.theme_seg)
        lay.addWidget(c1)

        # 02 同步与桌面：自动刷新 / 任务提醒仍是统一管理组；
        #    托盘运行与消息通知各自独立，默认都打开。
        #    拟人强度移到下方「拟人搜索默认设置」区，与其余拟人参数放在一起。
        c2 = Card(number="02", title=tr(lang, "sync_desktop"),
                  color=theme.current()["primary"])
        self.sync_seg = Segmented([tr(lang, "sync_off"), "15", "30", "60"],
                                  str(v["ui_sync_mode"]))
        add_row(c2, tr(lang, "sync_interval"), self.sync_seg)
        self.remind_sw = Switch(bool(v["ui_remind_mode"]))
        add_row(c2, tr(lang, "remind_group"), self.remind_sw)
        self.tray_sw = Switch(bool(v["ui_tray_mode"]))
        add_row(c2, tr(lang, "tray_group"), self.tray_sw)
        self.messages_sw = Switch(bool(v["ui_messages_mode"]))
        add_row(c2, tr(lang, "messages_group"), self.messages_sw)
        self.autostart_sw = Switch(bool(v["ui_launch_at_login"]))
        add_row(c2, tr(lang, "autostart"), self.autostart_sw)
        # 自动登录是「按账户」的标记，写在当前账号的 instance.json 里，
        # 不属于全局设置；与开机自启并排，开机自动进入的就是这个账户。
        self.auto_login_sw = Switch(instances.auto_login_enabled())
        add_row(c2, tr(lang, "auto_login"), self.auto_login_sw)
        lay.addWidget(c2)

        # 03 定时运行：一个开关 + 时间胶囊（搜索轮数等已固定为默认）
        c3 = Card(number="03", title=tr(lang, "schedule"),
                  subtitle=tr(lang, "schedule_hint"),
                  color=theme.current()["orange"])
        self.schedule_sw = Switch(bool(v["ui_schedule_enabled"]))
        add_row(c3, tr(lang, "schedule_on"), self.schedule_sw)
        times_head = QHBoxLayout()
        tl = QLabel(tr(lang, "start_times"))
        tl.setObjectName("body")
        tl.setStyleSheet("font-weight:600;")
        times_head.addWidget(tl)
        times_head.addStretch(1)
        # 「+」左侧是干净的时间输入框：空态只显示占位 --:--，没有秒段、
        # 没有上下箭头。直接敲四个数字（如 1530）就自动补成 15:30；留空时
        # 点 + 仍按「已有最大时间 +30 分钟」追加。最多 10 个时间点。
        self.time_input = QLineEdit()
        self.time_input.setObjectName("body")
        self.time_input.setPlaceholderText("--:--")
        self.time_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time_input.setMaxLength(5)
        self.time_input.setFixedWidth(84)
        self.time_input.textEdited.connect(self._on_time_text_edited)
        times_head.addWidget(self.time_input)
        add = QPushButton("+")
        add.setFixedWidth(30)
        add.clicked.connect(app.add_schedule_time)
        times_head.addWidget(add)
        self.schedule_add_btn = add
        c3.add_layout(times_head)
        self.times_host = QWidget()
        self.times_grid = QGridLayout(self.times_host)
        self.times_grid.setContentsMargins(0, 0, 0, 0)
        self.times_grid.setSpacing(6)
        c3.add(self.times_host)
        lay.addWidget(c3)

        # 04 积分日历：只显示有积分的时间；日=一排七个，周=一排一周
        c4 = Card(number="04", title=tr(lang, "calendar"),
                  color=theme.current()["green"])
        self.cal_seg = Segmented(["日", "周", "月"], v["ui_calendar_view"])
        c4.add(self.cal_seg)
        # 只在「有积分的过往月份」之间前后切换；月视图本身列出全部有积分
        # 月份，导航条会隐藏。无积分月份 / 未来月份不可能被切到。
        self.cal_nav = CalendarNav()
        self.cal_nav.prev_clicked.connect(
            lambda: self.app.step_calendar_month(-1))
        self.cal_nav.next_clicked.connect(
            lambda: self.app.step_calendar_month(1))
        c4.add(self.cal_nav)
        self.calendar = CalendarGrid()
        c4.add(self.calendar)
        lay.addWidget(c4)

        # 05 拟人搜索默认设置：与 01~04 同为 Card，正文只用 13px 常规字，
        # 不再叠长说明小字；悬浮提示全部用常驻状态行表达。
        ds = Card(number="05", title=tr(lang, "default_summary"),
                  color=theme.current()["purple"])
        self.level_seg = Segmented(["低", "中", "高"], v["ui_search_level"])
        ds.add(Row(tr(lang, "intensity"), self.level_seg))
        self.defaults_grid = QGridLayout()
        self.defaults_grid.setSpacing(5)
        ds.add_layout(self.defaults_grid)
        lay.addWidget(ds)

        # 06 运行环境：与 01~05 同为 Card。账号删除与环境删除两个入口都
        # 放在「当前环境」那一行；名称输入 / 新建 / 切换三个控件收成一个
        # 「账号设置」入口，点它进账户切换页，由那边的返回键回主界面。
        env = Card(number="06", title=tr(lang, "instance_title"),
                   color=theme.current()["primary"])
        self.env_rows = QVBoxLayout()
        self.env_rows.setSpacing(4)
        env.add_layout(self.env_rows)
        self.account_settings_btn = QPushButton(tr(lang, "account_settings"))
        self.account_settings_btn.setObjectName("acctBack")
        self.account_settings_btn.clicked.connect(app.show_accounts)
        env.add(self.account_settings_btn)
        lay.addWidget(env)

        # 07 关于：版本号取 config.APP_VERSION 单一真源，功能与版权只读展示，
        # 不使用悬浮提示，也不叠长篇说明小字。
        about = Card(number="07", title=tr(lang, "about"),
                     color=theme.current()["orange"])
        self.about_version = QLabel(
            tr(lang, "about_version").format(version=APP_VERSION))
        self.about_version.setObjectName("aboutVersion")
        about.add(self.about_version)
        for key in ("about_features", "about_copyright", "about_trademark"):
            lab = QLabel(tr(lang, key))
            lab.setObjectName("body")
            lab.setWordWrap(True)
            about.add(lab)
        lay.addWidget(about)

        # 工具：导出 / 抓取 / 恢复默认，都是一次点击的操作，不再是设置项
        tools = QHBoxLayout()
        b1 = QPushButton(tr(lang, "export_logs"))
        b1.clicked.connect(app.export_logs)
        b2 = QPushButton(tr(lang, "capture_html"))
        b2.clicked.connect(app.capture_html)
        tools.addWidget(b1, 1)
        tools.addWidget(b2, 1)
        lay.addLayout(tools)
        reset = QPushButton(tr(lang, "reset"))
        reset.setFlat(True)
        reset.clicked.connect(app.reset_defaults)
        lay.addWidget(reset)
        lay.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        self._connect_signals()
        self._enter_widgets = [c1, c2, c3, c4, ds, env, about]
        # 全界面不安装任何悬浮提示管理器，说明一律用常驻只读文字呈现。
        self.refresh_times()
        self.refresh_defaults_summary()
        self.refresh_instances()
        self.sync_placeholder_color()

    def sync_placeholder_color(self) -> None:
        """套用样式表会重置子控件 palette，这里在 QSS 之后重设占位色。"""
        pal = self.time_input.palette()
        pal.setColor(QPalette.ColorRole.PlaceholderText,
                     QColor(theme.current()["text_muted"]))
        self.time_input.setPalette(pal)

    def enter_widgets(self):
        return list(getattr(self, "_enter_widgets", []))

    def _connect_signals(self) -> None:
        b = self.app.set_pref
        self.lang_seg.changed.connect(lambda t: b("ui_language", t))
        self.theme_seg.changed.connect(lambda t: b("ui_theme", t))
        self.level_seg.changed.connect(lambda t: b("ui_search_level", t))
        self.sync_seg.changed.connect(lambda t: b("ui_sync_mode", t))
        self.remind_sw.toggled.connect(lambda x: b("ui_remind_mode", bool(x)))
        self.tray_sw.toggled.connect(lambda x: b("ui_tray_mode", bool(x)))
        self.messages_sw.toggled.connect(
            lambda x: b("ui_messages_mode", bool(x)))
        self.autostart_sw.toggled.connect(
            lambda x: b("ui_launch_at_login", bool(x)))
        self.auto_login_sw.toggled.connect(
            lambda x: instances.set_auto_login(instance_id(), bool(x)))
        self.schedule_sw.toggled.connect(
            lambda x: b("ui_schedule_enabled", bool(x)))
        self.cal_seg.changed.connect(lambda t: b("ui_calendar_view", t))

    def sync_from_settings(self) -> None:
        """落盘后回填 10 个控件，全程阻断信号避免回环。"""
        v = self.app.prefs
        widgets = [self.lang_seg, self.theme_seg, self.level_seg,
                   self.sync_seg, self.remind_sw, self.tray_sw,
                   self.messages_sw, self.autostart_sw, self.auto_login_sw,
                   self.schedule_sw, self.cal_seg]
        for w in widgets:
            w.blockSignals(True)
        try:
            self.lang_seg.set_value(v["ui_language"])
            self.theme_seg.set_value(v["ui_theme"])
            self.level_seg.set_value(v["ui_search_level"])
            self.sync_seg.set_value(str(v["ui_sync_mode"]))
            self.remind_sw.setChecked(bool(v["ui_remind_mode"]))
            self.tray_sw.setChecked(bool(v["ui_tray_mode"]))
            self.messages_sw.setChecked(bool(v["ui_messages_mode"]))
            self.autostart_sw.setChecked(bool(v["ui_launch_at_login"]))
            self.auto_login_sw.setChecked(instances.auto_login_enabled())
            self.schedule_sw.setChecked(bool(v["ui_schedule_enabled"]))
            self.cal_seg.set_value(v["ui_calendar_view"])
        finally:
            for w in widgets:
                w.blockSignals(False)
        self.refresh_times()
        self.refresh_defaults_summary()
        self.refresh_instances()

    def refresh_instances(self) -> None:
        """列出所有独立账号：名称旁放删除键，右侧放打开 / 设为默认。

        每个账号都独占 ``<数据根>/<id>/``，包括默认账号；因此**当前窗口
        正在使用的账号一律可删**，不再有「内置根目录不可删」的特权。
        """
        _clear_layout(self.env_rows)
        lang = self.app.lang
        for entry in instances.list_instances():
            outer = QVBoxLayout()
            outer.setSpacing(2)
            row = QHBoxLayout()
            row.setSpacing(4)
            # 所有账号地位相同：名称统一取 instance.json 的 label，
            # 不再对 default 做「内置 / 不可删」的特判。
            name = str(entry["label"])
            marks = []
            if entry["is_preferred_default"]:
                marks.append(tr(lang, "instance_preferred"))
            if entry["current"]:
                marks.append(tr(lang, "instance_current"))
            # 名称只显示可读名称，不附带括号里的实例 id；「当前 / 默认」
            # 用独立短标签，状态标记不会被 elide 吃掉。
            label = QLabel()
            label.setObjectName("body")
            label.setWordWrap(False)
            label.setText(QFontMetrics(label.font()).elidedText(
                name, Qt.TextElideMode.ElideRight, 120))
            row.addWidget(label, 1)
            if marks:
                mark = QLabel(" · ".join(marks))
                mark.setObjectName("body")
                mark.setWordWrap(False)
                row.addWidget(mark)
            ident = str(entry["id"])
            # 两个删除入口都只出现在「当前环境」这一行，紧贴环境名称：
            # 账号会话按环境独立保存，环境本身也只能删当前这一个。
            def add_btn(text, width, slot):
                b = QPushButton(text)
                b.setObjectName("envBtn")
                b.setFixedWidth(width)
                b.clicked.connect(slot)
                row.addWidget(b)

            if entry["current"]:
                add_btn(tr(lang, "account_delete_short"), 70,
                        self.app.delete_saved_account)
            if entry["can_delete"]:
                add_btn(tr(lang, "instance_delete"), 70,
                        lambda _c=False, i=ident: self.app.delete_instance(i))
            if not entry["current"]:
                add_btn(tr(lang, "instance_open"), 52,
                        lambda _c=False, i=ident: self.app.open_instance(i))
                # 「把其它环境设为默认」正好由非当前行完成；当前行不再叠
                # 第三个按钮，避免 392px 窄窗口把名称挤没。
                if entry["can_set_default"]:
                    add_btn(tr(lang, "instance_set_default"), 70,
                            lambda _c=False, i=ident:
                            self.app.set_default_instance(i))
            outer.addLayout(row)
            self.env_rows.addLayout(outer)

    def current_search_rounds(self) -> int:
        """「本次搜索 M 轮」：与 SearchRunner.for_pending() 完全同源。

        强度档位的 repeat 只是上限；这里按官方同步快照里尚缺的电脑端搜索
        次数取小，因此显示的数字就是下一次点「自动完成任务」真正会跑的轮数。
        """
        try:
            tasks = list(self.app.store.tasks_of_day(day_str()))
        except Exception:
            return 0
        return planned_rounds(tasks, vm.repeat_cap(self.app.prefs))

    def refresh_defaults_summary(self) -> None:
        """6 行拟人参数只读展示；强度切换、每次同步后都会刷新。

        旧 QLabel 必须先 setParent(None)：deleteLater() 只是排队删除，控件在
        事件循环处理前仍挂在父级上被绘制，连续切档会让新旧两行文字叠在一起
        （设置页长图里「16–29 秒 / 35%」的重影就是这个原因）。
        """
        _clear_layout(self.defaults_grid)
        rows = vm.default_settings_summary(
            self.app.prefs, self.app.lang,
            current_rounds=self.current_search_rounds(), compact=True)
        for i, (label, value) in enumerate(rows):
            cell = QLabel(f"{label} · <b>{value}</b>")
            cell.setTextFormat(Qt.TextFormat.RichText)
            cell.setObjectName("body")
            cell.setWordWrap(True)
            if i == 0:
                # 首行「最多 N 轮，本次 M 轮」单独占满一整行，
                # 避免两列网格把它挤成多行重叠。
                self.defaults_grid.addWidget(cell, 0, 0, 1, 2)
            else:
                self.defaults_grid.addWidget(cell, (i + 1) // 2, (i - 1) % 2)
    def _on_time_text_edited(self, text: str) -> None:
        """四个数字自动补冒号：1530 → 15:30；带冒号的手工输入不干预。"""
        cleaned = re.sub(r"[^0-9:]", "", text)[:5]
        digits = cleaned.replace(":", "")
        if ":" not in cleaned and len(digits) >= 3:
            cleaned = digits[:2] + ":" + digits[2:4]
        if cleaned != text:
            self.time_input.blockSignals(True)
            try:
                self.time_input.setText(cleaned)
                self.time_input.setCursorPosition(len(cleaned))
            finally:
                self.time_input.blockSignals(False)

    def refresh_times(self) -> None:
        times = list(self.app.prefs.get("ui_schedule_times", []))
        _clear_layout(self.times_grid)
        for i, text in enumerate(times):
            chip = TimeChip(text)
            chip.removed.connect(self.app.remove_schedule_time)
            self.times_grid.addWidget(chip, i // 3, i % 3)
        full = len(times) >= vm.SCHEDULE_MAX
        self.schedule_add_btn.setEnabled(not full)
        self.time_input.setEnabled(not full)

    def set_calendar(self, cells, title, summary, empty_text="") -> None:
        self.calendar.set_cells(cells, title, summary, empty_text)

    def set_calendar_nav(self, label: str, can_prev: bool,
                         can_next: bool, visible: bool) -> None:
        self.cal_nav.set_state(label, can_prev, can_next)
        self.cal_nav.setVisible(bool(visible))


# ---------------------------------------------------------------- 账户门面

class _AccountFacade:
    """``Application.apply_settings`` / 开机自启回退用到的最小接口。"""

    def __init__(self, window) -> None:
        self.window = window

    def collect(self) -> dict:
        keys = ("sync_interval_minutes", "sync_interval_value_minutes",
                "remind_time", "remind_time_value", "evening_remind_time",
                "evening_remind_time_value", "auto_run_enabled", "auto_run_times",
                "silent_when_all_done", "notify_after_sync", "close_to_tray",
                "sleep_when_all_done", "launch_at_login")
        s = self.window.settings
        return {k: s.get(k) for k in keys}

    def set_autostart(self, enabled: bool) -> None:
        sw = getattr(self.window.settings_page, "autostart_sw", None)
        if sw is not None:
            sw.blockSignals(True)
            sw.setChecked(bool(enabled))
            sw.blockSignals(False)


# ---------------------------------------------------------------- 唯一窗口

class ModernMainWindow(QWidget):
    """Application.window：单列界面 + 经典控制器门面。

    ``controller`` 为 ``Application`` 实例；为 None 时进入离线预览模式
    （只读同步可用，主按钮提示需要控制器）。
    """

    def __init__(self, controller=None, settings: Optional[Settings] = None,
                 store: Optional[Store] = None) -> None:
        super().__init__()
        self.setObjectName("modernRoot")
        self.controller = controller
        # SearchPanel._on_run_clicked 用 parent.app 读控制器；保留别名。
        self.app = controller
        self.settings = controller.settings if controller else (settings or Settings())
        self.store = controller.store if controller else (store or Store())
        ctl_notifier = getattr(controller, "notifier", None) if controller else None
        self.notifier = ctl_notifier or Notifier(logger=self.log)
        # 隐藏项与统一管理模式：首次启动 / 旧配置升级时写一次推荐默认，
        # 之后不再覆盖用户通过精简控件做出的选择。
        if not self.settings.get(vm.SIMPLIFY_MARKER):
            sp = self.settings.get("search_panel", {}) or {}
            try:
                current_level = int((sp or {}).get("level", 2) or 2)
            except (TypeError, ValueError, AttributeError):
                current_level = 2
            self.settings.update({**vm.defaults_patch(current_level),
                                  vm.SIMPLIFY_MARKER: True})
        # 把历史档位预设值对齐到当前 20/16/12（用户自定义过的值不动）。
        repeat_patch = vm.repeat_upgrade_patch(self.settings)
        if repeat_patch:
            self.settings.update(repeat_patch)
        # 旧 search_panel 只有 level/repeat：按当前档位补齐 6 项拟人参数。
        intensity_patch = vm.intensity_upgrade_patch(self.settings)
        if intensity_patch:
            self.settings.update(intensity_patch)
        self.prefs = settings_values(self.settings)
        self.lang = resolve_language(self.prefs["ui_language"])
        theme.set_scheme(theme.resolve_theme(self.prefs["ui_theme"]))
        self._workers: List[QThread] = []
        self._login_ok: Optional[bool] = None
        self._log_lines: deque[str] = deque(maxlen=500)
        self._syncing = False
        self._stopping = False
        # 积分日历：可切换集合 = 有积分且非未来的月份；None 表示跟随最近的
        # 一个（首次打开 / 同步后历史变化时自动落到最近有积分的过往月份）。
        self._cal_months: List[str] = []
        self._cal_month_key: Optional[str] = None

        self.setWindowTitle(window_title())
        # 单列界面不需要最大化。逐项 setWindowFlag 而不是对 windowFlags()
        # 做位与：后者在 Windows 上重建原生窗口时容易连系统菜单一起丢掉，
        # 标题栏关闭 X 会变灰。显式保留系统菜单 / 关闭 / 最小化，只关最大化。
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)
        self.setWindowFlag(Qt.WindowType.WindowSystemMenuHint, True)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        # 固定 392×760 的正常窗口尺寸：窗口管理器收到 min==max 的尺寸约束后
        # 不再提供最大化动作，Ubuntu 下双击标题栏也不会「变大又马上缩回」。
        # 392 与浏览器插件版 popup 的视觉宽度一致（高 DPI 由系统统一缩放）。
        self.setFixedWidth(392)
        self.setFixedHeight(760)
        self._restoring_normal = False

        # ---- 经典控制器要求的窗口接口（逐字沿用约定的类与信号） ----
        self.runner = SearchRunner(self)
        self.quick = QuickPanel(self)
        self.quick.hide()
        self.quick.run_pending_requested.connect(self._run_pending)
        self.quick.stop_requested.connect(self.stop_running)
        self.search = SearchPanel(self, self.runner, self.settings, self.save_settings)
        self.search.hide()
        self.act_sync = QAction("立即同步", self)
        self.act_sync.triggered.connect(lambda: self.sync_now())
        self.act_refresh = QAction("刷新界面", self)
        self.act_refresh.triggered.connect(self.refresh_all)
        self.addAction(self.act_sync)
        self.addAction(self.act_refresh)
        self.account = _AccountFacade(self)

        self.stack = QStackedWidget()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stack)
        self.rebuild_ui()
        self.setStyleSheet(theme.stylesheet())
        self.settings_page.sync_placeholder_color()
        self._wire_runner()
        self.refresh()

    def changeEvent(self, event) -> None:
        """极少数窗口管理器仍强行最大化时同步还原，不做异步 showNormal。

        旧的 QTimer.singleShot(0, showNormal) 会让窗口先变大、下一轮事件循环
        才缩回，Ubuntu 下肉眼可见抖一下；同步还原把状态改回 Normal 放在同
        一次事件处理里，配合固定尺寸，最大化实际已经不会再发生。
        """
        if (event.type() == QEvent.Type.WindowStateChange
                and self.isMaximized() and not self._restoring_normal):
            self._restoring_normal = True
            try:
                self.showNormal()
            finally:
                self._restoring_normal = False
        super().changeEvent(event)

    # ------------------------------------------------------------ 界面装配

    def rebuild_ui(self) -> None:
        effects.stop_animations(self)   # 避免旧控件动画在 deleteLater 后打空目标
        index = self.stack.currentIndex() if self.stack.count() else 0
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()
        # 账户选择页与主页、设置页同属一个页面栈：启动首屏就是它，
        # 不再有独立登录对话框进程。
        self.account_page = AccountPage(self)
        self.account_page.account_entered.connect(self.enter_account)
        self.account_page.account_created.connect(self.on_account_created)
        self.account_page.account_delete_requested.connect(
            lambda ident: self.delete_instance(ident, confirmed=True))
        self.account_page.back_requested.connect(self._back_from_accounts)
        self.stack.addWidget(self.account_page)
        self.home = HomePage(self)
        self.home.claim_requested.connect(self._on_claim_requested)
        self.settings_page = SettingsPage(self)
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.settings_page)
        self.stack.setCurrentIndex(
            index if 0 <= index < self.stack.count() else 0)
        self.account_page.refresh()
        self.home.set_login_badge(self._login_ok)
        self.sync_claim_state()
        self.setStyleSheet(theme.stylesheet())
        self.settings_page.sync_placeholder_color()
        # 对齐插件版 .enter：逐项淡入、依次错开（动画恒定开启）
        effects.stagger_enter(self.stack.currentWidget().enter_widgets())

    def show_settings(self) -> None:
        self.stack.setCurrentWidget(self.settings_page)
        self.settings_page.sync_from_settings()   # 内含默认摘要刷新
        self.refresh_calendar()
        effects.stagger_enter(self.settings_page.enter_widgets())

    def show_home(self) -> None:
        self.home.refresh_account_identity()
        self.stack.setCurrentWidget(self.home)
        self.refresh()
        effects.stagger_enter(self.home.enter_widgets())

    def show_accounts(self) -> None:
        # 记住从哪一页点进来的（通常是设置页的「账号设置」），返回时直接切
        # 回去，不重新装配页面：设置页的滚动位置、开关状态都保持原样。
        current = self.stack.currentWidget()
        if current is not self.account_page:
            self._account_return = current
        self.account_page.refresh()
        self.stack.setCurrentWidget(self.account_page)
        effects.stagger_enter(self.account_page.enter_widgets())

    def _back_from_accounts(self) -> None:
        target = getattr(self, "_account_return", None) or self.home
        self.stack.setCurrentWidget(target)
        if target is self.home:
            self.home.refresh_account_identity()
            self.refresh()

    def enter_account(self, ident: str) -> None:
        """进入选定账号；账号存在即可进入，没有登录门。

        本进程绑定的账号直接切主页；其它账号一律另起独立进程，并让新进程
        直接进主页。绝不把当前窗口切到本进程账号的主页——那正是「选了非
        默认账号却只打开默认账号」的根因。
        """
        if ident == instance_id():
            self.show_home()
            return
        ok = instances.launch_instance(ident, enter=True)
        if not ok:
            detail = "打开账户失败，请重试"
            self.account_page.set_status(detail)
            self.log(detail)
            return
        detail = f"已打开账户：{instance_label(ident)}"
        self.account_page.set_status(detail)
        self.log(detail)
        # 当前窗口只是「选择账号」的宿主：用户已经选定别的账号，本进程
        # 退出，让选中的账号成为唯一运行窗口。默认账号与其它账号地位
        # 完全相同，不会凭空多留一个窗口或托盘图标。
        if self.controller is not None:
            QTimer.singleShot(0, self.controller.quit)

    def on_account_created(self, ident: str) -> None:
        """只记一笔日志；新账号由用户点「进入账户」时经 enter_account 打开。"""
        self.log(f"已创建账户：{instance_label(ident)}，等待进入账户")

    # ------------------------------------------------------------ 控制器信号

    @staticmethod
    def _brief_run_error(msg: str) -> str:
        """浏览器原始异常只用来判因；状态行一律给可操作的简短中文。"""
        hint = browser_error_hint(msg)
        return "需要重新登录" if "登录" in hint else "运行失败，请稍后重试"

    def _wire_runner(self) -> None:
        self.runner.status.connect(self.set_status_message)
        self.runner.log.connect(lambda a, d: self.log(f"{a} {d}".strip()[:500]))
        self.runner.progress.connect(
            lambda cur, total: self.set_status_message(
                f"正在搜索，第 {cur} 项，共 {total} 项"))
        self.runner.finished.connect(
            lambda report: self.set_status_message(
                f"已完成搜索，成功 {report.ok_count} 项"))
        self.runner.failed.connect(
            lambda msg: self.set_status_message(self._brief_run_error(msg)))
        self.runner.running_changed.connect(lambda _a: self.update_running_state())

    # ------------------------------------------------------------ 可领取卡

    def set_claim_opening(self) -> None:
        """控制器在启动领取窗口时调用；由主页渲染绿色状态行。"""
        if hasattr(self, "home"):
            self.home.set_claim_opening()

    def _on_claim_requested(self) -> None:
        """卡片只发请求；闸门在控制器里再判一次，防状态竞态。"""
        ctl = self.controller
        if ctl is None:
            return
        opener = getattr(ctl, "open_claim_page", None)
        if opener is not None:
            opener()

    def sync_claim_state(self) -> None:
        """同步 / 登录态 / 运行态每次变化都重算这张卡是否可点。"""
        ctl = self.controller
        allowed = False
        if ctl is not None and hasattr(ctl, "claim_available"):
            try:
                allowed = bool(ctl.claim_available())
            except Exception:
                allowed = False
        if hasattr(self, "home"):
            self.home.set_claim_available(allowed)

    # ------------------------------------------------------------ 数据绑定

    def refresh(self) -> None:
        day = day_str()
        try:
            points = self.store.page_points(day)
            tasks = list(self.store.tasks_of_day(day))
            prog = progress_of(tasks)
            self.home.update_data(points, tasks, prog)
        except Exception:
            self.home.set_status("读取本地数据失败，请稍后重试")
        self.sync_claim_state()
        self.refresh_calendar()

    def refresh_calendar(self) -> None:
        try:
            rows = self.store.all_days()
            today = datetime.now().date()
            mode = self.prefs.get("ui_calendar_view", "周")
            # 可切换月份：有积分、且不是未来。历史新增 / 删除后仍保持用户
            # 当前选中的月份；选中的月份消失才回落到最近一个有积分的月份。
            self._cal_months = months_with_points(rows, today)
            if self._cal_month_key not in self._cal_months:
                self._cal_month_key = (self._cal_months[-1]
                                       if self._cal_months else None)
            if self._cal_month_key:
                year = int(self._cal_month_key[:4])
                month = int(self._cal_month_key[5:7])
            else:
                year, month = today.year, today.month
            month_line = (f"{year} / {month:02d}　"
                          f"{tr(self.lang, 'cal_month_total')} "
                          f"{month_total(rows, year, month)}")
            if mode == "月":
                cells = calendar_months(rows, today)
                title = tr(self.lang, "cal_month_title")
            elif mode == "日":
                cells = calendar_days(rows, year, month)
                title = month_line
            else:
                # 周视图按选中月份的周一起算，因此传该月任意一天即可。
                cells = calendar_week(rows, datetime(year, month, 1).date())
                title = month_line
            idx = (self._cal_months.index(self._cal_month_key)
                   if self._cal_month_key in self._cal_months else -1)
            nav_visible = mode != "月" and len(self._cal_months) > 0
            self.settings_page.set_calendar_nav(
                f"{year} / {month:02d}",
                can_prev=idx > 0,
                can_next=0 <= idx < len(self._cal_months) - 1,
                visible=nav_visible)
            self.settings_page.set_calendar(
                cells, title, calendar_summary(cells, self.lang),
                empty_text=tr(self.lang, "cal_empty"))
        except Exception:
            pass

    def step_calendar_month(self, delta: int) -> None:
        # 导航箭头：只在这份「有积分的过往月份」序列里前后移动一位。
        if not self._cal_months or self._cal_month_key not in self._cal_months:
            return
        idx = self._cal_months.index(self._cal_month_key) + int(delta)
        if not 0 <= idx < len(self._cal_months):
            return                                  # 到边界：按钮本来也已禁用
        self._cal_month_key = self._cal_months[idx]
        self.refresh_calendar()

    # ------------------------------------------------------------ 门面方法
    # 这些方法名与控制器约定一致，Application 可直接驱动本窗口。

    def refresh_all(self) -> None:
        self.refresh()
        # 官方任务进度变了，「目前搜索 M 轮」必须跟着变；强度档位的
        # 「至多 N 轮」不变，但 M 每次同步后都要重新按剩余搜索次数计算。
        try:
            self.settings_page.refresh_defaults_summary()
        except Exception:
            pass
        try:
            self.quick.update(self.store)
        except Exception:
            pass

    def set_busy(self, busy: bool, text: str = "") -> None:
        """统一由 update_running_state() 重算所有入口，避免同步/运行两套状态打架。

        同步结束时必须把状态行从最后一条进度（如「正在保存任务数据」）
        切走，否则界面会一直挂在「正在…」的蓝色忙碌态，看起来像卡死。
        """
        self.update_running_state()
        if text:
            self.set_status_message(text)
        elif not busy and not self.runner.is_running():
            running = self.controller is not None and self.controller.auto_running()
            if not running:
                self.set_status_message(tr(self.lang, "status.synced"))

    def set_status_message(self, text: str) -> None:
        if hasattr(self, "home"):
            self.home.set_status(text or tr(self.lang, "status.ready"))

    def set_login_status(self, text: str, ok: Optional[bool] = None) -> None:
        self._login_ok = ok
        if hasattr(self, "home"):
            self.home.set_login_badge(ok)
        self.sync_claim_state()
        self.log("登录状态：" + str(text))

    def update_running_state(self) -> None:
        """单一状态源：运行期变停止按钮 + 全面禁用同步；同步期只禁用按钮。"""
        ctl = self.controller
        running = bool(self.runner.is_running())
        if ctl is not None:
            running = bool(ctl.auto_running())
        prev_running = bool(getattr(self, "_prev_running", False))
        self._prev_running = running
        syncing = bool(getattr(self, "_syncing", False)) or (
            ctl is not None and bool(getattr(ctl, "_syncing", False)))
        # 真正收尾后自动解锁「正在停止」状态，避免按钮永久禁用。
        self._stopping = bool(self._stopping) and running
        if hasattr(self, "home"):
            self.home.set_running(running, self._stopping)
            self.home.set_busy(syncing)
        # 隐藏代理保留经典语义；托盘菜单不再依赖它的 enabled 决定能否点。
        self.quick.set_busy(syncing and not running)
        self.act_sync.setEnabled(not (running or syncing))
        if ctl is not None:
            ctl.update_tray_actions()
            # 运行 → 空闲的边沿：补上期间被拦下的同步（活动点击 / 打开任务页 /
            # 用户主动停止都走这里，不必给每种结束方式单独挂信号）。
            if prev_running and not running:
                QTimer.singleShot(0, ctl._on_auto_run_finished)
        self.sync_claim_state()

    def run_pending_tasks(self, settings=None) -> bool:
        """逐字沿用 MainWindow.run_pending_tasks：仅执行未完成的电脑端搜索。"""
        if self.runner.is_running():
            self.set_status_message("任务正在运行")
            return False
        config = settings if settings is not None else self.search._collect()
        params = SearchRunner.for_pending(self.store, config)
        if params is not None and not params["keyword_sources"] and not params["keywords"]:
            self.set_status_message("请先设置搜索词")
            return False
        if params is None:
            self.set_status_message("暂无待办搜索")
            return False
        return self.runner.start(params)

    def stop_running(self) -> None:
        """防误操作：先锁定按钮，再停止；期间不再响应任何启动/同步动作。"""
        self._stopping = True
        if hasattr(self, "home"):
            self.home.set_running(True, stopping=True)
            self.home.set_status(tr(self.lang, "status.stopping"))
        if self.controller is not None:
            self.controller.cancel_pending_actions()
            self.runner.stop()
            self.controller._opener.stop()
        else:
            self.runner.stop()
        self.update_running_state()

    # ------------------------------------------------------------ 主按钮

    def _run_pending(self):
        """与托盘「自动完成未完成任务」完全同一入口。"""
        if self.controller is not None:
            return self.controller.run_pending_tasks()
        self.set_status_message("离线预览，暂不可用")
        return False

    def primary_clicked(self) -> None:
        """点击「自动完成任务」→ Application.run_pending_tasks()。

        运行期若被调用（例如快捷键/外部入口），一律视为停止请求，绝不重复启动。
        """
        if getattr(self, "_stopping", False) or (
                self.controller is not None and self.controller.auto_running()):
            self.log("运行期间忽略重复启动，转为停止请求")
            self.stop_running()
            return
        self.log("点击自动完成任务（经典链路）")
        self._run_pending()

    # ------------------------------------------------------------ 同步

    def sync_now(self) -> None:
        if self.controller is not None:
            self.controller.sync_now()
            return
        # 离线预览：本地只读同步，不参与经典自动链路
        if self._syncing:
            return
        self._syncing = True
        self.home.set_status(tr(self.lang, "status_syncing"))
        runner = SyncRunner(self.store, day_str(), self)
        runner.progress.connect(lambda m: self.home.set_status(m))
        runner.ok.connect(self._on_preview_sync_ok)
        runner.fail.connect(self._on_preview_sync_fail)
        runner.finished.connect(lambda: self._forget_worker(runner))
        self._workers.append(runner)
        runner.start()

    def _on_preview_sync_ok(self, out: dict) -> None:
        self._syncing = False
        self._login_ok = True
        self.home.set_login_badge(True)
        self.refresh()
        self.home.set_status(tr(self.lang, "status_ok"))
        self.log("预览同步成功")

    def _on_preview_sync_fail(self, message: str) -> None:
        self._syncing = False
        if "未登录" in message or "登录页" in message:
            self._login_ok = False
            self.home.set_login_badge(False)
        self.home.set_status(message)
        self.log("预览同步失败（保留上次快照）：" + message)

    def _forget_worker(self, worker) -> None:
        self._workers = [w for w in self._workers if w is not worker]

    # -------------------------------------------------- 本机账号删除

    def delete_saved_account(self) -> None:
        """删除当前环境独立保存的账号会话；两道确认，均默认「否」。"""
        first = QMessageBox.question(
            self, tr(self.lang, "account_delete"),
            "第一步确认：将删除当前环境独立保存的账号会话（加密凭证、遗留明文文件"
            "与应用独立浏览器配置中的登录态）。\n"
            "积分记录、设置与其它环境不受影响；删除后需由本人在登录窗口重新登录。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if first != QMessageBox.StandardButton.Yes:
            return
        second = QMessageBox.question(
            self, "再次确认 · 删除账号",
            "最后确认：此操作不可恢复，将立即清除本机保存的账号会话。\n"
            "积分记录、设置与其它环境不受影响。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if second != QMessageBox.StandardButton.Yes:
            self.set_status_message("已取消删除账号")
            return
        try:
            AuthManager().logout()
        except Exception as exc:
            self.log(f"删除账号失败：{exc}")
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        self.set_login_status(tr(self.lang, "signed_out"), False)
        if self.controller is not None:
            try:
                self.controller._last_sync_ok = False
                self.controller.set_login_status("已退出登录", False)
            except Exception:
                pass
        done = tr(self.lang, "account_deleted")
        self.log(done)
        self.set_status_message(done)

    # ------------------------------------------------------------ 登录

    def open_login(self) -> None:
        if self.controller is not None:
            self.controller.login()
            return
        dlg = LoginDialog(self)
        dlg.login_state_changed.connect(self._set_login_state)
        QTimer.singleShot(0, dlg.check_status)
        dlg.exec()
        self.refresh()

    def _set_login_state(self, ok: bool) -> None:
        self._login_ok = bool(ok)
        self.home.set_login_badge(self._login_ok)

    # ------------------------------------------------------------ 设置

    def save_settings(self, data: dict) -> bool:
        if self.controller is not None:
            return self.controller.save_settings(data)
        return self.settings.update(data)

    def set_pref(self, key: str, value: Any) -> None:
        patch = vm.pref_to_settings(self.prefs, key, value)
        if self.controller is not None:
            self.controller.apply_settings(patch)
        else:
            self.settings.update(patch)
        self.prefs = vm.settings_values(self.settings)
        try:
            self.search._load_settings()      # 经典 SearchPanel 同步回填
        except Exception:
            pass
        self.log(f"设置 {key} = {value} → {patch}")

        if key == "ui_theme":
            theme.set_scheme(theme.resolve_theme(value))
            self.rebuild_ui()
            self.refresh()
            effects.fade_in(self)   # 对齐 View Transition
        elif key == "ui_language":
            self.lang = resolve_language(value)
            self.rebuild_ui()
            self.refresh()
            effects.fade_in(self)
        elif key == "ui_calendar_view":
            self.refresh_calendar()
        self.settings_page.sync_from_settings()

    def add_schedule_time(self) -> None:
        """点一次 +：填了时间按填的来，留空从已有最大时间 +30 分钟。"""
        times = list(self.prefs.get("ui_schedule_times", []))
        page = getattr(self, "settings_page", None)
        manual = page.time_input.text().strip() if page is not None else ""
        if manual:
            candidate = manual
        else:
            candidate = vm.next_schedule_time(times)
            if candidate is None:
                msg = ("启动时间最多 10 个" if len(times) >= vm.SCHEDULE_MAX
                       else "一天内已无可用时段")
                self.set_status_message(msg)
                self.log("未追加启动时间：" + msg)
                return
        try:
            new_times = normalize_run_times(times + [candidate])
        except ValueError as exc:
            self.set_status_message(str(exc))
            return
        self.set_pref("ui_schedule_times", new_times)
        if page is not None:
            page.time_input.clear()

    def remove_schedule_time(self, value: str) -> None:
        times = [t for t in self.prefs.get("ui_schedule_times", []) if t != value]
        self.set_pref("ui_schedule_times", times)

    def reset_defaults(self) -> None:
        ret = QMessageBox.question(
            self, tr(self.lang, "reset"),
            "恢复全部设置与隐藏项的默认值（历史记录和登录会话不受影响）。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        patch = vm.reset_patch()
        if self.controller is not None:
            self.controller.apply_settings(patch)
        else:
            self.settings.update(patch)
        self.prefs = vm.settings_values(self.settings)
        self.lang = resolve_language(self.prefs["ui_language"])
        theme.set_scheme(theme.resolve_theme(self.prefs["ui_theme"]))
        try:
            self.search._load_settings()
        except Exception:
            pass
        self.rebuild_ui()
        self.refresh()
        self.log("已恢复默认设置")

    # ------------------------------------------------------------ 多开环境

    def open_instance(self, ident: str) -> None:
        """打开已存在的环境；同环境已运行时由它自己的单实例 IPC 唤醒并切主页。"""
        ok = instances.launch_instance(ident, enter=True)
        detail = f"已打开环境 {ident}" if ok else f"打开环境 {ident} 失败"
        self.home.set_detail(detail)
        self.log(detail)

    def set_default_instance(self, ident: str) -> None:
        """把某个账号设为启动默认；标记只写各账号自己的 instance.json。"""
        try:
            entry = instances.set_default_instance(ident)
        except (ValueError, OSError) as exc:
            self.home.set_detail(str(exc))
            self.log(f"设为默认环境失败：{exc}")
            return
        detail = (f"已设为默认环境：{entry['label']}（{entry['id']}）· "
                  + tr(self.lang, "instance_set_default_done"))
        page = getattr(self, "settings_page", None)
        if page is not None:
            page.refresh_instances()
        self.home.set_detail(detail)
        self.log(detail)

    def delete_instance(self, ident: str, confirmed: bool = False) -> None:
        """删除账号：两道确认；删当前账号时关窗口，删其它账号只刷新列表。"""
        if self.runner.is_running() or self._syncing:
            self.set_status_message(tr(self.lang, "instance_busy"))
            return
        if not confirmed:
            buttons = (QMessageBox.StandardButton.Yes |
                       QMessageBox.StandardButton.No)
            first = QMessageBox.question(
                self, tr(self.lang, "instance_delete_title"),
                tr(self.lang, "instance_delete_q1"), buttons,
                QMessageBox.StandardButton.No)
            if first != QMessageBox.StandardButton.Yes:
                return
            second = QMessageBox.question(
                self, tr(self.lang, "instance_delete_title"),
                tr(self.lang, "instance_delete_q2"), buttons,
                QMessageBox.StandardButton.No)
            if second != QMessageBox.StandardButton.Yes:
                self.set_status_message("已取消删除环境")
                return

        is_current = ident == instance_id()
        self.log(f"准备删除账号 {ident}")
        if is_current:
            # 删除之后绝不再调用任何会落到 data_dir() 的接口，否则
            # instance_home() 的 mkdir 会把刚删掉的目录原地建回来。
            try:
                self.store.close_thread_connection()
            except Exception:
                pass
        try:
            result = instances.delete_instance(ident)
        except (ValueError, OSError) as exc:
            self.home.set_detail(f"删除账号失败：{exc}")
            QMessageBox.warning(self, tr(self.lang, "instance_delete_title"),
                                str(exc))
            return
        if result.get("is_current"):
            detail = tr(self.lang, "instance_deleted")
            self.set_status_message(detail)
            self.home.set_detail(detail)
            if self.controller is not None:
                QTimer.singleShot(0, self.controller.quit)
            else:
                QTimer.singleShot(0, self.close)
            return
        detail = "账号已删除"
        self.home.set_detail(detail)
        self.account_page.set_status(detail)
        self.log(detail)
        self.settings_page.refresh_instances()

    # ------------------------------------------------------------ 日志 / 抓取

    def log(self, message: str) -> None:
        """唯一运行日志 ``debug.log``：一条 INFO，不再另写一份 run.log。"""
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {redact(message)}"
        self._log_lines.append(line)   # deque(maxlen) 自动丢弃最旧一行，不整表拷贝
        if self.prefs.get("ui_log_enabled", True):
            debug_log.info("ui", redact(message))

    def export_logs(self) -> None:
        default = str(data_dir() / timestamped_zip_name("run-log"))
        path, _ = QFileDialog.getSaveFileName(
            self, tr(self.lang, "export_logs"), default, "Zip (*.zip)")
        if not path:
            return
        path = ensure_timestamped_zip(path)
        try:
            dbg = debug_log.debug_log_path()
            # 只读日志尾部：长期运行后不把整份文件加载进内存。
            raw = debug_log.read_recent_text()
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                # 磁盘只有 debug.log 一份；run.log / search_actions.jsonl 都是
                # 导出时按级别或前缀生成的视图，不另存重复内容。
                summary = debug_log.run_log_view(raw)
                z.writestr("run.log", summary or "\n".join(self._log_lines) + "\n")
                if dbg.exists():
                    z.write(dbg, arcname="debug.log")
                actions = debug_log.action_log_view(raw)
                if actions.strip():
                    z.writestr("search_actions.jsonl", actions)
                notes = [
                    "运行日志已脱敏；分享前请再自行检查。",
                    f"导出时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
                    "应用只在数据目录保留 debug.log 一份运行日志；",
                    "run.log 是从中过滤出的日常操作级视图（不含 DEBUG 与堆栈）。",
                    "search_actions.jsonl 是从 ACTION 前缀行还原的结构化行为日志。",
                    "debug.log：DEBUG 细目与 ERROR 完整堆栈，含异常类型、",
                    "traceback 与上下文键值，用于排查问题。",
                ]
                z.writestr("README.txt", "\n".join(notes) + "\n")
            self.home.set_detail("运行日志已导出：" + path)
            self.log("已导出运行日志：" + Path(path).name)
            debug_log.debug("export", "运行日志 zip 已导出", path=path)
        except Exception as exc:
            debug_log.error("export", "导出运行日志失败", exc=exc, path=path)
            self.home.set_detail("导出失败：" + redact(str(exc))[:100])

    def capture_html(self) -> None:
        default = str(data_dir() / timestamped_zip_name("rewards-pages"))
        path, _ = QFileDialog.getSaveFileName(
            self, tr(self.lang, "capture_html"), default, "Zip (*.zip)")
        if not path:
            return
        path = ensure_timestamped_zip(path)
        self.home.set_detail("正在抓取网页")
        runner = CaptureRunner(Path(path), self)
        runner.done.connect(lambda p: (self.home.set_detail("已保存：" + p),
                                       self.log("已导出关键网页")))
        runner.fail.connect(lambda m: self.home.set_detail(m))
        runner.finished.connect(lambda: self._forget_worker(runner))
        self._workers.append(runner)
        runner.start()

    # ------------------------------------------------------------ 关闭

    def closeEvent(self, event) -> None:
        for w in list(self._workers):
            try:
                if w.isRunning():
                    w.requestInterruption()
                    w.wait(5000)
            except RuntimeError:
                pass
        ctl = self.controller
        if should_hide_in_tray(ctl):
            event.ignore()
            self.hide()
            return
        event.accept()
        # 托盘运行关闭时不再常驻后台：关闭窗口即彻底退出进程。
        if ctl is not None:
            QTimer.singleShot(0, ctl.quit)
