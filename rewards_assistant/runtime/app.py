"""应用控制器：托盘、调度器、同步线程与窗口生命周期。

唯一界面的控制器：``_ensure_window()`` 创建 ``ui.ModernMainWindow``，
托盘「自动完成未完成任务」与主界面主按钮都落到 ``run_pending_tasks()``，
执行链路与经典窗口共用同一份 Python 代码。整轮自动任务（活动卡片点击 +
电脑端拟人搜索）在 **同一个真实 Edge** 里完成：Playwright 同步对象不能跨
线程复用，因此由 ``ActivityWorker`` 持有唯一的 ``pw`` / ``context`` / ``page``
并把它们注入 ``api.run_human_search()``，不再关掉浏览器后重新打开。
"""
from __future__ import annotations

import gc
import re
import sys
import threading
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from rewards_assistant.ui.main_window import ModernMainWindow

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QMenu, QMessageBox, QSystemTrayIcon,
)

from rewards_assistant.core import (autostart, debug_log, housekeeping,
                                    sync_state)
from rewards_assistant.automation.activity_worker import ActivityWorker
from rewards_assistant.core.auth import AuthManager
from rewards_assistant.automation.claim import (CLAIM_SYNC_FALLBACK_SECONDS, CLAIM_URL, claim_ready,
                    open_claim_window, short_claim_error)
from rewards_assistant.core.credentials import CookieStore
from rewards_assistant.core.config import (APP_TITLE, APP_VERSION, Settings, instance_id,
                     instance_label, single_instance_key, win_app_id,
                     window_title)
from rewards_assistant.core.fonts import bootstrap, pick_qt_font_family
from rewards_assistant.automation.local_browser import open_url as open_in_browser
from rewards_assistant.core.notifier import Notifier
from rewards_assistant.automation.opener import PendingOpener, random_gap
from rewards_assistant.core.pending import all_reward_tasks_done, pending_activity_links, pending_activity_items
from rewards_assistant.core.storage import Store, day_str
from rewards_assistant.core.sync import StatusWorker, SyncWorker
from rewards_assistant.automation.timing import ms_text
from rewards_assistant.ui.icons import app_icon
from rewards_assistant.ui.login_dialog import LoginDialog
# 实际监听一律走 ``single_instance_key()``，让不同环境各有自己的 IPC
# 通道、可同时运行。

# 唤醒 / 休眠值守时网络常常还没就绪：这类错误只是「服务端暂时不可用」，
# 不是登录失效。不弹系统通知、不改登录状态，按退避静默重试即可。
TRANSIENT_SYNC_MARKERS = (
    "超时", "429", "5xx", "暂时不可用", "网络或服务异常",
    "不是登录失效", "稍后重试", "页面返回空内容",
    "timeout", "timed out", "connection", "temporarily unavailable",
)
WAKE_NETWORK_GRACE_SEC = 60
SYNC_RETRY_DELAYS_SEC = (30, 120, 300)
# HTTP 408 / 429 / 5xx 这类纯数字状态码，文案里未必带「429」字面以外的描述
_TRANSIENT_STATUS_RE = re.compile(r"\b(?:408|429|5\d{2})\b")


def is_transient_sync_error(message: str) -> bool:
    """网络超时 / 429 / 5xx / 服务暂时不可用：与「未登录」严格区分。"""
    text = str(message or "")
    if any(k in text for k in ("未登录", "会话已过期", "会话不可用", "Cookie")):
        return False
    low = text.lower()
    return (bool(_TRANSIENT_STATUS_RE.search(text))
            or any(k.lower() in low for k in TRANSIENT_SYNC_MARKERS))


def _set_win_app_id() -> None:
    """Windows 下给进程设置 AppUserModelID；多开时按实例区分通知来源。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(win_app_id())
    except Exception:
        pass


class Application(QObject):
    """把数据层、界面层和系统集成粘在一起的控制器。"""

    # 领取窗口在后台线程里等用户关闭；结束时回到主线程复位卡片闸门，
    # 并补一次同步（用户手动关窗即视为领取完成）。
    # claim_opened 在页面成功打开后发出；若 30 秒内关闭事件始终没捕获到，
    # claim_fallback_sync_requested 触发兜底刷新（去重，避免与关窗同步连发）。
    claim_finished = Signal()
    claim_opened = Signal()
    claim_sync_requested = Signal()
    claim_fallback_sync_requested = Signal()

    def __init__(self, argv: list) -> None:
        super().__init__()
        self.argv = argv
        self.start_minimized = "--minimized" in argv
        # 账户选择页已经替用户选好了账号：这个进程直接进主页，
        # 不再把账户选择页又显示一遍。
        self.start_enter = "--enter" in argv
        # 从开始菜单 / 桌面快捷方式 / dash 再打开、且已有账号在运行：
        # 只弹一个独立的账号入口页，不动已运行窗口的现场。
        # ``--accounts`` 是 2.6.7 早期的内部参数，按同义兼容。
        self.start_picker = ("--picker" in argv or "--accounts" in argv)
        self.settings = Settings()
        self.store = Store()
        self._sleep_day = str(self.settings.get("sleep_until_day", "") or "")
        self._pending_sleep = False
        self.notifier: Optional[Notifier] = None
        self.window: Optional["ModernMainWindow"] = None
        # 再启动类入口弹出的独立账号入口页；不加入主窗口页面栈
        self._picker = None
        self.tray: Optional[QSystemTrayIcon] = None
        # run() 里才会设为真正的 QApplication；提前关闭窗口时 quit() 也能安全兜底。
        self.app: Optional[QApplication] = None
        self._workers: list = []
        # 窗口可能在调度器建好前就保存设置；先给安全默认值。
        self._fired: set = set()
        self._next_sync: Optional[datetime] = None
        # 跨天唤醒后网络往往还没就绪：宽限期内不发起自动同步，避免刚恢复
        # 就撞上超时 / 429 / 5xx。短暂失败按退避静默重试，不弹通知。
        self._wake_grace_until: Optional[datetime] = None
        self._sync_retry = 0
        self._last_points: Optional[int] = None
        self._last_done_notified_day = ""
        self._after_sync: set[str] = set()
        # 整轮运行结束后无条件补一次同步；仅用此标志去重，避免连发两次。
        self._post_run_sync_pending = False
        self._last_page_enrichment: Optional[datetime] = None
        self._sync_enrich_current = False
        self._activity_worker: Optional[ActivityWorker] = None
        self._activity_then_search = False
        # 「可领取」卡：只有最近一次同步成功才算有可信快照；领取窗口开着时
        # 闸门关闭，避免连点开出多个 Edge。线程是 daemon，不阻塞退出。
        self._last_sync_ok = False
        self._claim_opening = False
        self._claim_thread: Optional[threading.Thread] = None
        self._claim_stop = threading.Event()
        # 一次领取只同步一次：正常关窗与 30 秒兜底共用这个去重标志。
        self._claim_sync_done = False
        self.claim_finished.connect(self._on_claim_finished)
        self.claim_opened.connect(self._on_claim_opened)
        self.claim_sync_requested.connect(self._on_claim_closed)
        self.claim_fallback_sync_requested.connect(self._on_claim_sync_fallback)

        # 逐个打开任务页的调度器（第一个立即，之后随机间隔）
        self._opener = PendingOpener(self._gap_seconds,
                                     open_in_browser)
        self._opener.opened.connect(self._on_opened)
        self._opener.failed.connect(self._on_open_failed)
        self._opener.waiting.connect(self._on_waiting)
        self._opener.countdown.connect(self._on_countdown)
        self._opener.finished.connect(self._on_open_finished)
        self._opener.stopped.connect(self._on_open_stopped)

    # ------------------------------------------------------------------ 启动

    def run(self) -> int:
        # --enter / --minimized / --picker 是本应用内部参数，已在 __init__
        # 里读走，不再交给 Qt 解析（Qt 只关心 -style / -platform 这类）。
        qt_argv = [a for a in self.argv
                   if a not in ("--enter", "--minimized", "--picker",
                                "--accounts")]
        app = QApplication(qt_argv)
        app.setApplicationName(APP_TITLE)
        # X11 下用此 desktop id 把运行中的窗口绑定到启动器/任务栏图标。
        # Wayland 由 compositor 按 app_id 自行注册，重复调用会让 xdg portal 报
        # "Connection already associated with an application ID"，故跳过。
        if (sys.platform.startswith("linux")
                and str(app.platformName()).lower() != "wayland"):
            app.setDesktopFileName("ms-rewards-assistant")
        app.setApplicationVersion(APP_VERSION)
        app.setQuitOnLastWindowClosed(False)
        app.setWindowIcon(app_icon())
        _set_win_app_id()
        self._setup_fonts(app)
        self.app = app

        if self._already_running():
            return 0

        ident = instance_id()
        self._log(f"当前环境：{instance_label()}（{ident}）· "
                  f"IPC {single_instance_key()}")
        self.notifier = Notifier(logger=self._log)
        # 主界面真正开始运行才登记；启动器再点图标时靠它判断要唤醒哪个窗口。
        from rewards_assistant.core import instances as _instances
        try:
            _instances.mark_running()
        except OSError:
            pass
        self._build_scheduler()
        # 长期运行：启动时先清一次历史产物，之后每 24 小时再清一次并回收内存。
        # 用独立定时器而不是塞进 30 秒的 _tick，避免高频路径上做磁盘扫描。
        housekeeping.daily_housekeeping()
        self._housekeeping_timer = QTimer(self)
        self._housekeeping_timer.setInterval(24 * 60 * 60 * 1000)
        self._housekeeping_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._housekeeping_timer.timeout.connect(self._daily_housekeeping)
        self._housekeeping_timer.start()
        if self._sleep_day == datetime.now().date().isoformat():
            # 真正释放 QWidget / Qt 图表；保留一个极轻量的 QTimer 和单实例 IPC。
            self._log("今日任务已经完成：低内存守护中，跨天自动恢复托盘")
            return app.exec()
        self._sleep_day = ""
        self.settings.set("sleep_until_day", "")
        self._ensure_window()
        if self.start_enter:
            self.window.show_home()
        self._build_tray()
        if not self.start_minimized or self.tray is None:
            self.window.show()
        else:
            self._log("已随系统启动，隐藏到托盘")

        self._migrate_labels()
        self._prune_zero_tasks()
        if self.settings.get("sync_interval_minutes", 0):
            # 初次自动同步本身就会校验登录态，避免再发一次重复请求；
            # 两页并发下载后首屏可更快拿到真值，无需再等 3 秒。
            self.set_login_status("正在检查登录状态", None)
            # 纯 HTTP 同步没有冷启动，窗口一显示就立即取数。
            QTimer.singleShot(0, lambda: self.sync_now(auto=True))
        else:
            self.check_login_status()
        if self.settings.get("sleep_when_all_done", False) and self._all_done():
            QTimer.singleShot(0, self.sleep_today)
        return app.exec()

    def _ensure_window(self) -> None:
        if self.window is not None:
            return
        # 唯一界面：截图复刻的单列窗口。它实现了 refresh_all / set_busy /
        # quick / runner / search / account 等 MainWindow 的门面接口，
        # 因此本控制器（含 run_pending_tasks 自动链路）逐字无需改动。
        from rewards_assistant.ui.main_window import ModernMainWindow
        self.window = ModernMainWindow(self)
        self.window.runner.finished.connect(
            lambda _report: self._on_auto_run_finished())

    def _setup_fonts(self, app) -> None:
        """打包后目标机可能没有中文字体，这里把内置字体注册上。"""
        try:
            info = bootstrap()
        except Exception as exc:
            self._log(f"字体初始化失败（不影响启动）：{exc}")
            return
        family = info.get("qt_family") or pick_qt_font_family()
        if family:
            try:
                from PySide6.QtGui import QFont  # noqa: PLC0415

                app.setFont(QFont(family))
            except Exception:
                pass
        if info.get("frozen"):
            self._log(
                f"打包模式：内置字体 {info.get('bundle_fonts', 0)} 个，"
                f"界面 {info.get('qt_family') or '系统默认'}")

    def _run_once_migration(self, key: str, version: int, action,
                            ok_message: str, fail_message: str) -> None:
        """一次性数据迁移的公共骨架：版本达标即跳过，异常只记日志不阻断。

        ``self.window`` 在启动早期可能尚未创建，此时只落库、不触发界面刷新；
        异常只记日志不阻断，版本号照常写入。
        """
        if int(self.settings.get(key, 0) or 0) >= version:
            return
        try:
            n = action()
            if n:
                self._log(ok_message.format(n=n))
                if self.window is not None:
                    self.window.refresh_all()
        except Exception as exc:
            self._log(f"{fail_message}：{exc}")
        self.settings.set(key, version)

    def _prune_zero_tasks(self) -> None:
        """启动时清掉历史库里不给积分的任务，只跑一次。"""
        self._run_once_migration(
            "prune_version", 1, self.store.prune_zero_point_tasks,
            "已过滤 {n} 条不给积分的任务", "过滤零积分任务失败")

    def _migrate_labels(self) -> None:
        """升级后把库里的旧活动 ID 刷成中文名，只跑一次。"""
        self._run_once_migration(
            "labels_version", 2, self.store.retranslate_names,
            "已把 {n} 条历史任务名刷新为中文", "任务名刷新失败")

    @staticmethod
    def _send_ipc(socket, payload: bytes) -> None:
        socket.write(payload)
        socket.flush()
        socket.waitForBytesWritten(300)
        socket.disconnectFromServer()

    def _already_running(self) -> bool:
        """单实例：已有进程在跑就发消息，由它弹窗 / 切页。"""
        key = single_instance_key()
        payload = (b"picker" if self.start_picker else
                   (b"home" if self.start_enter else b"show"))
        socket = QLocalSocket()
        socket.connectToServer(key)
        if socket.waitForConnected(300):
            self._send_ipc(socket, payload)
            return True
        # 再启动类入口：启动器按 running_pid 挑的账号可能已没有 IPC server
        # （进程休眠 / pid 残留被复用），逐一试其它账号的通道。否则本进程
        # 会退化成「又开一个完整主窗口」，独立入口页就永远弹不出来。
        if self.start_picker:
            from rewards_assistant.core import instances

            for entry in instances.account_summaries():
                alt = single_instance_key(str(entry["id"]))
                if alt == key:
                    continue
                probe = QLocalSocket()
                probe.connectToServer(alt)
                if probe.waitForConnected(150):
                    self._send_ipc(probe, b"picker")
                    return True
        QLocalServer.removeServer(key)
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self._on_new_connection)
        self.server.listen(key)
        return False

    def _on_new_connection(self) -> None:
        conn = self.server.nextPendingConnection()
        if conn is None:
            return
        conn.readyRead.connect(lambda: self._handle_ipc(conn))

    def _handle_ipc(self, conn) -> None:
        data = bytes(conn.readAll()).decode("utf-8", "ignore")
        conn.disconnected.connect(conn.deleteLater)
        # 再启动类入口：弹独立账号入口页；``accounts`` 是旧报文别名。
        # 特意不调用 show_window / show_accounts / show_home，已运行
        # 窗口的页面栈与滚动位置完全不动。
        if "picker" in data or "accounts" in data:
            self.show_picker()
        elif "home" in data:
            self.show_window()
            if self.window is not None:
                self.window.show_home()
        elif "show" in data:
            self.show_window()
        elif "quit" in data:
            self.quit()

    # -------------------------------------------------- 再启动类入口（QQ 式）

    def show_picker(self) -> None:
        """弹出独立的账号入口页，已运行窗口的现场一律不动。

        对应 QQ 的「开始菜单 / 桌面快捷方式 / dock 再启动」：已有会话在跑时
        屏幕上多一个账号入口页，而不是把原窗口切到账户设置页。入口页是本
        进程里的第二个顶层窗口，不加入主窗口页面栈，因此休眠期（window 为
        None、托盘隐藏）点击图标同样有可见反馈。
        """
        from rewards_assistant.ui import theme
        from rewards_assistant.ui.account_page import AccountPage
        from rewards_assistant.ui.viewmodel import resolve_language

        if self._picker is not None:
            self._picker.refresh()
            self._picker.show()
            self._picker.raise_()
            self._picker.activateWindow()
            return
        # 独立入口页没有上级页面可返回：不创建返回键。
        page = AccountPage(standalone=True)
        page.set_language(resolve_language(
            str(self.settings.get("ui_language", "") or "")))
        page.setWindowTitle(APP_TITLE)
        page.setWindowIcon(app_icon())
        # 与主窗口完全相同的默认长宽：固定 392×760，不留独立的最小高度；
        # 同样关掉最大化动作，避免 Linux 下双击标题栏「变大又缩回」。
        page.setFixedSize(theme.WINDOW_W, theme.WINDOW_H)
        page.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)
        page.setStyleSheet(theme.stylesheet())
        page.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        page.account_entered.connect(self._on_picker_enter)
        page.account_created.connect(
            lambda ident: self._log(
                f"已创建账户：{instance_label(ident)}，等待进入账户"))
        page.account_delete_requested.connect(self._on_picker_delete)
        page.destroyed.connect(self._on_picker_destroyed)
        self._picker = page
        page.show()
        page.raise_()
        page.activateWindow()

    def _on_picker_destroyed(self, *_args) -> None:
        self._picker = None

    def _close_picker(self) -> None:
        if self._picker is not None:
            self._picker.close()

    def _on_picker_delete(self, ident: str) -> None:
        """入口页内删除：能交给主窗口就复用它的清理，休眠期才走数据层。"""
        from rewards_assistant.core import instances

        if self.window is not None:
            self.window.delete_instance(ident, confirmed=True)
        else:
            try:
                instances.delete_instance(ident)
            except (OSError, ValueError) as exc:
                self._log(f"删除账号失败：{exc}")
        if self._picker is not None:
            self._picker.refresh()

    def _ask_duplicate_login(self, label: str) -> bool:
        """「该账号已登录、不能重复登录」的可感知提示，附切换旁路。"""
        from rewards_assistant.ui.account_page import ACCOUNT_I18N
        from rewards_assistant.ui.viewmodel import resolve_language

        lang = resolve_language(str(self.settings.get("ui_language", "") or ""))
        t = ACCOUNT_I18N["en" if lang == "en" else "zh"]
        box = QMessageBox(self._picker)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(t["dup_title"])
        box.setText(t["dup_body"].format(label=label))
        switch = box.addButton(t["dup_switch"],
                               QMessageBox.ButtonRole.AcceptRole)
        box.addButton(t["dup_cancel"], QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is switch

    def _switch_to_running_account(self, ident: str) -> None:
        """把已登录账号的窗口唤到前台；本进程账号直接恢复现场。"""
        if ident == instance_id():
            self.show_window()
        else:
            from rewards_assistant.core import instances

            # 不带 --enter：IPC 发 "show"，只置前台、不改那个窗口的页面栈
            instances.launch_instance(ident)
        self._close_picker()

    def _on_picker_enter(self, ident: str) -> None:
        """入口页点「打开」：重复登录明确提示，未运行的账号才另起进程。"""
        from rewards_assistant.core import instances

        running = ident == instance_id() or instances.instance_running(ident)
        if running:
            if self._ask_duplicate_login(instance_label(ident)):
                self._switch_to_running_account(ident)
            return
        ok = instances.launch_instance(ident, enter=True)
        if not ok:
            detail = "打开账户失败，请重试"
            if self._picker is not None:
                self._picker.set_status(detail)
            self._log(detail)
            return
        self._log(f"已打开账户：{instance_label(ident)}")
        self._close_picker()

    # ------------------------------------------------------------------ 托盘

    def tray_enabled(self) -> bool:
        """托盘运行总开关；旧配置回落 close_to_tray，保留用户既有选择。"""
        return bool(self.settings.get(
            "tray_enabled", self.settings.get("close_to_tray", True)))

    def messages_enabled(self) -> bool:
        """消息通知总开关；旧配置回落 notify_after_sync。"""
        return bool(self.settings.get(
            "messages_enabled", self.settings.get("notify_after_sync", True)))

    def _destroy_tray(self) -> None:
        """彻底移除托盘图标与菜单；关闭窗口后进程不再常驻后台。"""
        if hasattr(self, "_tray_retry"):
            self._tray_retry.stop()
        if self.tray is not None:
            self.tray.hide()
            self.tray.setContextMenu(None)
            if self.notifier is not None:
                self.notifier.attach(None)
            self.tray.deleteLater()
            self.tray = None
        # 托盘可能从未建过（例如启动时「托盘运行」就是关的），此时这些
        # 属性还不存在，直接读取会 AttributeError 打断启动。
        menu = getattr(self, "_tray_menu", None)
        if menu is not None:
            menu.deleteLater()
        self._tray_menu = None
        self._tray_title = None
        self.act_tray_sync = None
        self.act_tray_run = None

    def _apply_tray_mode(self) -> None:
        """设置切换时即时生效：开则建托盘，关则销毁，无需重启。"""
        if self.tray_enabled():
            self._build_tray()
        else:
            self._destroy_tray()
            self._log("托盘运行已关闭：不显示托盘图标，关闭窗口将彻底退出")

    def _build_tray(self) -> None:
        """创建托盘；登录桌面较慢时延后重试，恢复后采用内置应用图标。

        「托盘运行」关闭时不创建任何 QSystemTrayIcon，也不启动重试定时器。
        """
        if not self.tray_enabled():
            self._destroy_tray()
            return
        if self.tray is not None:
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            if not hasattr(self, "_tray_retry"):
                self._log("系统托盘尚未就绪，窗口照常显示；将定期检测托盘服务")
                self._tray_retry = QTimer(self)
                self._tray_retry.setInterval(8000)
                self._tray_retry.timeout.connect(self._build_tray)
                self._tray_retry.start()
            return
        if hasattr(self, "_tray_retry"):
            self._tray_retry.stop()
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.notifier.attach(self.tray)

        # 设定父窗口并保存引用，避免无父级 QMenu 在函数结束后被释放。
        # 顶部显示当前账户昵称（只读标题，不可点），下面仍只保留 4 个动作项；
        # 不显示鼠标悬浮提示。昵称取本进程绑定账号的 instance_label 单一真源。
        self._tray_menu = QMenu(self.window)
        menu = self._tray_menu
        self._tray_title = menu.addAction(instance_label())
        self._tray_title.setEnabled(False)
        menu.addSeparator()
        menu.addAction("显示主页面").triggered.connect(self.show_window)
        self.act_tray_sync = menu.addAction("立即同步")
        self.act_tray_sync.triggered.connect(self.window.act_sync.trigger)
        self.act_tray_run = menu.addAction("自动完成任务")
        self.act_tray_run.triggered.connect(self._on_tray_run)
        menu.addAction("退出").triggered.connect(self.quit)
        menu.aboutToShow.connect(self.update_tray_actions)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        self.update_tray_actions()

    def auto_running(self) -> bool:
        """自动运行期间：浏览器任务（搜索 / 活动点击 / 逐个打开）正在执行。"""
        runner = getattr(getattr(self, "window", None), "runner", None)
        if runner is not None and bool(runner.is_running()):
            return True
        activity = getattr(self, "activity_running", None)
        if activity is not None and activity():
            return True
        if bool(getattr(getattr(self, "_opener", None), "running", False)):
            return True
        return False

    def _on_tray_run(self) -> None:
        """托盘同一入口：空闲启动、运行期停止，绝不误触发第二次运行。"""
        if self.window is None:
            return
        if self.auto_running():
            self.window.stop_running()
        else:
            self.window.quick.tasks_btn.click()

    def update_tray_actions(self) -> None:
        """菜单弹出时刷新昵称与动作态：改名即时生效，运行期同步禁用。"""
        if self.tray is None or self.window is None:
            return
        title = getattr(self, "_tray_title", None)
        if title is not None:
            title.setText(instance_label())
        running = self.auto_running()
        self.act_tray_sync.setEnabled(self.window.act_sync.isEnabled() and not running)
        self.act_tray_run.setText("停止自动运行" if running else "自动完成任务")
        # 停止请求已发出但线程尚未收尾时禁用，防止连点；其余时刻始终可点。
        self.act_tray_run.setEnabled(
            not getattr(self.window, "_stopping", False)
            and (running or self.window.act_sync.isEnabled()))

    def _on_auto_run_finished(self) -> None:
        """所有浏览器任务结束：解除同步限制并补一次同步。"""
        self._log("自动运行已结束，解除同步限制")
        self._request_post_run_sync()

    def _request_post_run_sync(self) -> None:
        """运行结束后统一同步一次；多处结束信号共用，去重避免连发两次。"""
        if getattr(self, "_post_run_sync_pending", False):
            return
        self._post_run_sync_pending = True
        QTimer.singleShot(2500, self._do_post_run_sync)

    def _do_post_run_sync(self) -> None:
        self._post_run_sync_pending = False
        self.sync_now(auto=True)

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick,
                      QSystemTrayIcon.ActivationReason.Trigger):
            self.show_window()

    def show_window(self) -> None:
        if self._sleep_day:
            self._wake_from_sleep(show=True)
            return
        self._ensure_window()
        if self.tray_enabled() and self.tray is None:
            self._build_tray()
        if self.window.isVisible():
            self.window.raise_()
            self.window.activateWindow()
        else:
            self.window.show()
            self.window.raise_()
            self.window.activateWindow()

    # ------------------------------------------------------------------ 调度

    def _build_scheduler(self) -> None:
        self.timer = QTimer(self)
        self.timer.setInterval(30_000)
        self.timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self._today = datetime.now().date()
        self._fired: set = set()
        if self.settings.get("auto_run_fired_day") == self._today.isoformat():
            saved = self.settings.get("auto_run_fired_times", [])
            if isinstance(saved, list):
                self._fired.update(f"run:{t}" for t in saved if isinstance(t, str))
        self._next_sync: Optional[datetime] = None
        interval = int(self.settings.get("sync_interval_minutes") or 0)
        if interval:
            self._next_sync = datetime.now() + self._next_sync_delay(interval)

    def _tick(self) -> None:
        now = datetime.now()
        if getattr(self, "_sleep_day", ""):
            if now.date().isoformat() != self._sleep_day:
                self._wake_from_sleep(show=False)
            else:
                return

        # 跨天：重置提醒与已触发标记、刷新界面
        if now.date() != self._today:
            self._today = now.date()
            self._fired.clear()
            self._remember_run_day(now)
            # 低内存守护 / 唤醒过程中窗口可能尚未建好，30 秒调度器不该
            # 因为一次跨天 tick 抛 AttributeError 打断后续定时判断。
            if self.window is not None:
                self.window.refresh_all()
            self._toast("新的一天，今日任务已重置，加油 💪")

        # 自动同步
        interval = int(self.settings.get("sync_interval_minutes") or 0)
        if interval and self._next_sync and now >= self._next_sync:
            # _tick 可被离线 exec 提取单测，抖动用内置 __import__ 保证作用域自足。
            jitter_s = round(__import__("random").uniform(-0.25, 0.25), 3)
            self._next_sync = now + timedelta(minutes=interval, seconds=jitter_s)
            self.sync_now(auto=True)
        elif interval and self._next_sync is None:
            jitter_s = round(__import__("random").uniform(-0.25, 0.25), 3)
            self._next_sync = now + timedelta(minutes=interval, seconds=jitter_s)

        clock = now.strftime("%H:%M")
        # 各时刻每天只触发一次，最多 10 个且由 Settings 保证去重。
        if self.settings.get("auto_run_enabled", False):
            for time_text in self.settings.get("auto_run_times", []):
                marker = f"run:{time_text}"
                if clock == time_text and marker not in self._fired:
                    self._fired.add(marker)
                    self._remember_run_day(now)
                    self._request_run_pending(scheduled=True)

        for key, setting_key in (("morning", "remind_time"),
                                 ("evening", "evening_remind_time")):
            when = self.settings.get(setting_key) or ""
            if when and key not in self._fired and clock == when:
                self._fired.add(key)
                self._remind(key)

    def _remember_run_day(self, now: datetime) -> None:
        """记录已触发的时间；程序重启也不重复执行当天同一个时间点。"""
        data = {"auto_run_fired_day": now.date().isoformat(),
                "auto_run_fired_times": sorted(m[4:] for m in self._fired if m.startswith("run:"))}
        try:
            self.settings.update(data)
        except (OSError, ValueError) as exc:
            self._log(f"持久化定时触发记录失败：{exc}")

    def _all_done(self) -> bool:
        day = self.store.daily(day_str())
        if day is None:
            return False
        tasks = self.store.tasks_of_day(day_str())
        return bool(day["all_done"]) or all_reward_tasks_done(tasks)

    def open_pending_pages(self) -> None:
        """手动逐个打开未完成任务页；不再与定时自动运行重复调度。"""
        if self.auto_running():
            self._log("自动运行正在执行，忽略打开任务页请求")
            return
        if self._all_done():
            self._log("任务已全部完成，无需再打开任务页")
            return
        # 活动卡片可能在当天发生变化，定时点击前始终同步官方任务列表。
        self._after_sync.add("open")
        self.window.update_running_state()
        self.sync_now(auto=True)

    def run_pending_tasks(self) -> None:
        """今日页及托盘的统一入口：先同步官方状态，再针对待办执行。"""
        self._request_run_pending(scheduled=False)

    def _request_run_pending(self, *, scheduled: bool) -> None:
        if self._all_done():
            self._log("今日全部任务已完成，忽略启动时间点")
            if not scheduled:
                self._toast("今日任务已全部完成，无需运行")
            return
        if self.window is None:
            return
        # 运行期一律忽略新的启动意图，且不排队 _after_sync —— 否则定时时间点
        # 会在本轮结束后又拉起一轮，属于典型的误操作放大。
        if self.auto_running():
            self._log("自动运行正在执行，忽略本次启动请求")
            return
        # 同步期间不丢弃启动意图；同步成功后再次核对完成状态。
        self._after_sync.add("run")
        self.window.update_running_state()
        if getattr(self, "_syncing", False):
            self._log("同步尚未完成，自动运行将在同步后继续判断")
            return
        self._log("定时任务开始同步" if scheduled else "开始同步未完成任务")
        self.sync_now(auto=True)

    def cancel_pending_actions(self) -> None:
        """“停止”同时取消等待同步完成后再执行的动作。"""
        if self._after_sync:
            self._after_sync.clear()
            self._log("已取消同步后排队的自动任务")
        if self.activity_running():
            self._activity_worker.request_stop()
            self._activity_then_search = False
            self._log("正在停止活动卡片点击任务…")
        if self.window is not None:
            self.window.update_running_state()

    def activity_running(self) -> bool:
        return self._activity_worker is not None and self._activity_worker.isRunning()

    def _pending_search_params(self) -> Optional[dict]:
        """本轮待办电脑端搜索的参数；没有待办或来源为空时返回 None。"""
        if self.window is None:
            return None
        from rewards_assistant.ui.legacy import SearchRunner
        try:
            config = self.window.search._collect()
        except Exception as exc:
            config = dict(self.settings.get("search_panel", {}) or {})
            debug_log.warn("auto_run", "读取搜索表单失败，改用已保存设置",
                           exc=exc)
        try:
            params = SearchRunner.for_pending(self.store, config)
        except Exception as exc:
            debug_log.error("auto_run", "计算本轮搜索参数失败", exc=exc)
            return None
        if params is None:
            return None
        if not params.get("keyword_sources") and not params.get("keywords"):
            self._log("搜索词来源为空，跳过本轮拟人搜索")
            return None
        return params

    def _start_activity_clicks(self, tasks: list, *, then_search: bool = False) -> None:
        """一个真实 Edge 里先点击活动卡片、再拟人搜索；整轮结束后统一同步。

        Playwright 同步对象不能跨线程复用，所以搜索不再另起 ``SearchWorker``
        （那会关掉这个 Edge 再开一个新的），而是把同一个 ``context`` / ``page``
        注入 ``api.run_human_search()``，在 ActivityWorker 的线程内续跑。
        """
        if self.activity_running() or self.window.runner.is_running():
            self._log("活动点击或电脑端搜索正在执行，不重复启动")
            return
        if not tasks:
            if then_search:
                self._start_pc_search()
            else:
                self._set_open_progress("没有需要点击的活动卡片")
            return
        options = dict(self.settings.get("search_panel", {}) or {})
        try:
            # 优先使用账户设置当前表单值，和电脑端搜索共用 profile 等配置。
            options.update(self.window.search._collect())
        except Exception as exc:
            debug_log.warn("auto_run", "读取搜索表单失败，改用已保存设置",
                           exc=exc)
        search_params = self._pending_search_params() if then_search else None
        worker = ActivityWorker(
            tasks, browser_options=options,
            gap_range=(5, 10), search_params=search_params,
            parent=self,
        )
        self._activity_worker = worker
        # 搜索已并入同一个 worker，不再需要「结束后再起一轮搜索」的后续动作。
        self._activity_then_search = False
        worker.progress.connect(self._on_activity_progress)
        worker.completed.connect(self._on_activity_completed)
        worker.finished.connect(lambda: self._on_activity_worker_exited(worker))
        worker.finished.connect(worker.deleteLater)
        worker.start()
        debug_log.debug("auto_run", "自动任务启动（单浏览器）",
                        tasks=len(tasks),
                        with_search=search_params is not None)
        self.window.update_running_state()

    def _on_activity_progress(self, message: str) -> None:
        self._log(message)
        self._set_open_progress(message)

    def _on_activity_completed(self, stats: dict) -> None:
        self._log(f"Rewards 活动点击结束：点击 {stats['clicked']}/{stats['total']}，"
                  f"操作失败 {len(stats['unconfirmed'])}，未找到 {len(stats['missing'])}；"
                  f"状态将在运行结束后统一同步核验")
        if stats.get("error"):
            self._log("活动点击错误：" + stats["error"])
        if stats.get("verify_rounds"):
            delta = stats.get("points_delta")
            delta_text = "积分口径未读到" if delta is None else f"积分变化 {int(delta):+d} 分"
            self._log(f"核验完成：确认 {int(stats.get('verified', 0) or 0)}/{stats['total']} 项，"
                      f"补点 {len(stats.get('reclicks') or [])} 次，{delta_text}；"
                      f"未确认 {len(stats.get('unverified') or [])} 项")
        search = stats.get("search") or {}
        if search:
            self._log(f"同一浏览器内拟人搜索完成：成功 {search.get('ok', 0)} / "
                      f"失败 {search.get('fail', 0)}，"
                      f"点击 {search.get('clicked', 0)} 次")
        if stats.get("search_error"):
            self._log("拟人搜索失败：" + stats["search_error"])
        if stats.get("stopped"):
            self._activity_then_search = False
            self._set_open_progress("已停止自动任务")
        else:
            self._set_open_progress(
                f"已点击 {stats['clicked']} 项，稍后同步")
        # 不插同步、不另起搜索：整个链路结束后由 _on_auto_run_finished 补同步。
        self.window.update_running_state()

    def _on_activity_worker_exited(self, worker) -> None:
        if self._activity_worker is worker:
            self._activity_worker = None
        if self.window is not None:
            self.window.update_running_state()
        if self._pending_sleep and not self._is_busy():
            QTimer.singleShot(0, self.sleep_today)

    def _open_pending_links(self, snap=None) -> None:
        """兼容旧“定时打开”设置：现在实际执行 Rewards 活动卡片点击。"""
        if self._all_done():
            self._log("全部完成，跳过 Rewards 活动点击")
            return
        if snap is None:
            self._log("缺少同步后的任务快照，跳过自动点击")
            return
        self._start_activity_clicks(pending_activity_items(snap.tasks))

    def _start_pc_search(self) -> None:
        # 电脑端搜索仍由拟人搜索运行器负责，移动端不在桌面伪造完成。
        if not self.window.run_pending_tasks():
            tasks = self.store.tasks_of_day(day_str())
            if any(t["key"] == "mobile_search" and not t["complete"]
                   and int(t["points_max"]) > int(t["points_earned"]) for t in tasks):
                self._log("移动端搜索仍未完成，需要在移动设备上操作")

    def _run_pending_from_snapshot(self, snap=None) -> None:
        if self._all_done():
            self._log("同步确认全部完成，忽略本次启动")
            return
        if snap is None:
            self._log("缺少官方任务快照，无法定位活动卡片")
            self._start_pc_search()
            return
        activities = pending_activity_items(snap.tasks)
        if activities:
            self._start_activity_clicks(activities, then_search=True)
        else:
            self._start_pc_search()

    def _remind(self, key: str) -> None:
        row = self.store.daily(day_str())
        if self._all_done() and self.settings.get("silent_when_all_done", True):
            self._log("今日任务已完成，跳过提醒")
            return
        if row is None:
            self._toast("今天的积分任务还没开始，点圆环同步一下吧")
            return
        # 任务剩余分与账户余额净变化是不同指标，必须按任务逐项计算。
        tasks = self.store.tasks_of_day(day_str())
        left_points = sum(max(0, int(t["points_max"]) - int(t["points_earned"]))
                          for t in tasks)
        left_tasks = max(0, int(row["tasks_total"]) - int(row["tasks_done"]))
        title = "早间打卡提醒" if key == "morning" else "晚间补做提醒"
        self._toast(f"{title}：还剩 {left_tasks} 项 / 约 {left_points} 分")

    # ------------------------------------------------------------ 可领取积分

    def claim_available(self) -> bool:
        """此刻是否真的能领取；任何一项不确定都返回 False（卡片无动作）。

        快照取本实例 ``rewards.db`` 的页面真值，登录态取最近一次检测，凭证
        取本实例 ``CookieStore``。运行 / 同步 / 已有领取窗口期间一律关闭。
        """
        claimable = None
        try:
            claimable = self.store.page_points(day_str()).get("claimable")
        except Exception:
            return False
        try:
            has_cookies = bool(CookieStore().load())
        except Exception:
            has_cookies = False
        win = getattr(self, "window", None)
        try:
            login_ok = getattr(win, "_login_ok", None)
        except RuntimeError:
            # 窗口 C++ 对象已回收：登录态未知，按不能领取处理。
            login_ok = None
        return claim_ready(
            claimable, login_ok, has_cookies,
            syncing=bool(getattr(self, "_syncing", False)),
            running=self.auto_running(),
            opening=bool(getattr(self, "_claim_opening", False)),
            last_sync_ok=bool(getattr(self, "_last_sync_ok", False)),
        )

    def _sync_claim_card(self) -> None:
        win = getattr(self, "window", None)
        try:
            if win is not None and hasattr(win, "sync_claim_state"):
                win.sync_claim_state()
        except RuntimeError:
            pass

    def _claim_log(self, message: str) -> None:
        """只写一条运行日志，不弹 toast、不改状态行、不动任务数据。"""
        self._log(message)

    def open_claim_page(self) -> None:
        """点「可领取」卡：再校验一次 → 后台打开**本实例账号**的官网领取页。

        用后台线程而非系统默认浏览器：多开时日常 Edge 可能登录着另一个账号，
        `os.startfile` / `xdg-open` 会把用户带到错账号。这里用当前实例加密
        凭证注入全新空 Edge profile，窗口一直保留到用户手动关闭。
        """
        if not self.claim_available():
            return
        self._claim_opening = True
        self._claim_sync_done = False
        self._claim_stop.clear()
        self._sync_claim_card()
        self._show_claim_opening()
        store = CookieStore()
        tag = f"{instance_label()}（{instance_id()}）"

        def worker() -> None:
            opened = False
            try:
                opened = bool(open_claim_window(
                    store=store, url=CLAIM_URL, stop_event=self._claim_stop,
                    on_opened=lambda: self.claim_opened.emit(),
                    on_close_undetected=(
                        lambda: self.claim_fallback_sync_requested.emit()),
                    log=lambda a, d: self._claim_log(f"[领取] {tag} {a} {d}".strip())))
            except Exception as exc:
                # 会话失效 / 官网已无可领取 / 浏览器启动失败：静默，不弹提示。
                self._claim_log(f"[领取] {tag} 未打开：{short_claim_error(exc)}")
                debug_log.error("claim", "领取窗口未能打开", exc=exc,
                                instance=tag)
            finally:
                self.claim_finished.emit()
                # 用户手动关闭领取窗口 = 领取完成；应用退出触发的关闭不同步。
                if opened and not self._claim_stop.is_set():
                    self.claim_sync_requested.emit()

        t = threading.Thread(target=worker, name="claim-window", daemon=True)
        self._claim_thread = t
        t.start()

    def _on_claim_finished(self) -> None:
        self._claim_thread = None
        self._claim_opening = False
        self._sync_claim_card()

    def _show_claim_opening(self) -> None:
        """点击后把圆环下状态行改成绿色提示；离线桩窗口没有该方法则跳过。"""
        win = getattr(self, "window", None)
        setter = getattr(win, "set_claim_opening", None)
        if callable(setter):
            try:
                setter()
            except Exception:
                pass

    def _on_claim_opened(self) -> None:
        """领取页成功打开：记录细目，兜底时钟在 claim.py 的轮询里计时。"""
        self._claim_sync_done = False
        self._log(f"领取页已打开；若未检测到关闭事件，"
                  f"{int(CLAIM_SYNC_FALLBACK_SECONDS)} 秒后自动刷新积分")
        debug_log.debug("claim", "领取页打开，兜底计时开始",
                        fallback_seconds=CLAIM_SYNC_FALLBACK_SECONDS)

    def _on_claim_sync_fallback(self) -> None:
        """关闭事件检测失败：距成功打开 30 秒，兜底刷新一次积分状态。"""
        if self._claim_sync_done:
            return
        self._log("未检测到领取窗口关闭事件，按兜底策略刷新积分")
        debug_log.warn("claim", "关闭事件未捕获，触发 30 秒兜底同步",
                       fallback_seconds=CLAIM_SYNC_FALLBACK_SECONDS)
        self._on_claim_closed()

    def _on_claim_closed(self) -> None:
        """关窗或兜底：回到主线程自动同步一次积分（两者只触发一次）。"""
        if self._claim_sync_done:
            return
        self._claim_sync_done = True
        try:
            self.sync_now(auto=True)
        except Exception as exc:
            self._log(f"领取后自动同步失败：{type(exc).__name__}")
            debug_log.error("claim", "领取后自动同步失败", exc=exc)

    # ------------------------------------------------------------------ 同步

    def sync_now(self, auto: bool = False) -> None:
        if getattr(self, "_sleep_day", ""):
            if auto:
                return
            self._wake_from_sleep(show=False)
        # 刚跨天唤醒时网络常未就绪，宽限期内一律不做自动同步。
        grace = getattr(self, "_wake_grace_until", None)
        if auto and grace is not None and datetime.now() < grace:
            return
        self._sync_auto = bool(auto)
        if getattr(self, "_syncing", False):
            if not auto:
                self._toast("同步正在进行中，请稍候…")
            return
        # 自动运行期间禁止同步：手动入口给明确提示，定时/后台入口静默跳过，
        # 等本轮运行结束后由 _request_post_run_sync() 统一补一次。
        if self.auto_running():
            if not auto:
                self._toast("自动运行期间禁止同步，结束后会自动同步一次")
            return
        self._syncing = True
        self.window.set_busy(True, "正在同步积分")
        # 兼容「页面补充」冷却字段；两页 HTML 每次同步都会并发读取，
        # 该开关不再触发任何额外网络请求。
        now = datetime.now()
        last = getattr(self, "_last_page_enrichment", None)
        enrich = last is None or (now - last) >= timedelta(minutes=45)
        # 等官方 API 确认成功后才启动冷却计时；网络失败可立即重试。
        self._sync_enrich_current = enrich
        worker = SyncWorker(self.store, day_str(), self, enrich_pages=enrich)
        worker.progress.connect(lambda msg: self.window.set_busy(True, msg))
        worker.succeeded.connect(self._on_sync_ok)
        worker.failed.connect(self._on_sync_fail)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(lambda: self._forget_worker(worker))
        worker.start()
        self._workers.append(worker)

    def _on_sync_ok(self, payload: dict) -> None:
        self._syncing = False
        self._sync_retry = 0
        self._wake_grace_until = None
        # 「距上次同步过近」的跳过不带新页面，保留上一次的可信标记；
        # 只有真正完成一次同步才刷新「最近同步时间」。
        if not payload.get("skipped"):
            self._last_sync_ok = True
            sync_state.record(True, "已登录 · 同步正常")
        if getattr(self, "_sync_enrich_current", False):
            self._last_page_enrichment = datetime.now()
        self._sync_enrich_current = False
        summary = payload["summary"]
        snap = payload["snapshot"]
        self.window.set_busy(False)
        self.window.refresh_all()

        earned = int(summary.get("points_earned") or 0)
        from rewards_assistant.core.points import points_display
        total = int(summary.get("points_max") or 0)
        available, _level, _official = self.store.latest_available()
        earned_text = points_display(summary.get("points_source", "task_fallback"), earned)
        text = f"{earned_text} · 任务 {snap.tasks_done}/{len(snap.tasks)}（任务上限约 {total}）"
        if snap.balance_valid:
            text += f" · 账户可用 {available:,}"
        self._log(text)
        # 页面「可领取」只提醒、不代领；降级 / 结构变化提示如实展示
        extra = payload.get("message") or ""
        if extra and extra != "同步完成（只读，进度以官网为准）":
            self._log(extra)

        if self.settings.get("notify_after_sync", True):
            if summary.get("all_done"):
                # 自动同步可能每小时运行，完成提醒一天只发送一次。
                today = day_str()
                if self._last_done_notified_day != today:
                    self._toast(f"今日任务已全部完成 🎉  {text}")
                    self._last_done_notified_day = today
            elif self._last_points is not None and earned > self._last_points:
                self._toast(f"今日积分变化：{text}")
        self._last_points = earned
        self.set_login_status("已登录 · 同步正常", True)

        actions = self._after_sync.copy()
        self._after_sync.clear()
        if "run" in actions:
            self._run_pending_from_snapshot(snap)
        elif "open" in actions:
            self._open_pending_links(snap)
        elif "search" in actions:
            self._start_pc_search()
        self.window.update_running_state()
        if self._all_done() and (self._pending_sleep or
                self.settings.get("sleep_when_all_done", False)):
            QTimer.singleShot(0, self.sleep_today)

    def _on_sync_fail(self, message: str) -> None:
        self._syncing = False
        # 读取不完整 / 未登录 / 网络异常：本地可领取值只是旧快照，卡片无动作。
        self._last_sync_ok = False
        self._sync_enrich_current = False
        self._after_sync.clear()
        win = getattr(self, "window", None)
        transient = is_transient_sync_error(message)
        if transient:
            # 超时 / 429 / 5xx / 服务暂时不可用不是登录失效。低内存休眠与
            # 刚唤醒时最容易撞上：只写一条 WARN，不弹通知、不改登录状态、
            # 不重复写 INFO 流水，按退避静默重试，等下一个定时周期兜底。
            debug_log.warn("sync", "同步暂时不可用，稍后自动重试", detail=message)
            if win is not None:
                win.update_running_state()
                win.set_busy(False, "")
            sched = getattr(self, "_schedule_sync_retry", None)
            if callable(sched):
                sched()
            return
        debug_log.error("sync", "同步失败", detail=message)
        sync_state.record(False, message)
        brief = ("未登录或会话已过期，请重新登录"
                 if any(k in message for k in ("未登录", "会话", "Cookie"))
                 else "同步失败，请稍后重试")
        if win is not None:
            win.update_running_state()
            win.set_busy(False, brief)
        self._log(message)
        if "Cookie" in message or "未登录" in message or "会话" in message:
            self.set_login_status("未登录或会话已过期", False)
        else:
            self.set_login_status("网络或服务异常（保留登录状态）", None)
        # 登录失效属于严重错误：即使消息通知关闭也提醒，否则用户只会看到
        # 界面停在旧数据，不知道同步已经失败。
        self._toast(message, severe=True)

    def _schedule_sync_retry(self) -> None:
        """瞬时失败后按 30s / 120s / 300s 退避，最多三轮，全程静默。"""
        n = int(getattr(self, "_sync_retry", 0))
        if n >= len(SYNC_RETRY_DELAYS_SEC):
            debug_log.warn("sync", "自动同步重试次数用尽，等待下一个定时周期")
            return
        delay = SYNC_RETRY_DELAYS_SEC[n]
        self._sync_retry = n + 1
        self._next_sync = datetime.now() + timedelta(seconds=delay)
        QTimer.singleShot(delay * 1000, lambda: self.sync_now(auto=True))

    def check_login_status(self) -> None:
        self.set_login_status("检测中…", None)
        worker = StatusWorker(self)
        worker.done.connect(
            lambda ok, msg: self.set_login_status("已登录，可直接同步" if ok else msg, ok))
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(lambda: self._forget_worker(worker))
        worker.start()
        self._workers.append(worker)

    def set_login_status(self, text: str, ok: Optional[bool]) -> None:
        if self.window is not None:
            self.window.set_login_status(text, ok)

    def login(self) -> None:
        dlg = LoginDialog(self.window)

        def on_login_changed(ok):
            # 会话更新后，下次同步应重新完整读取两页。
            if ok:
                self._last_page_enrichment = None
            self.set_login_status("已登录，可直接同步" if ok else "未登录", ok)

        dlg.login_state_changed.connect(on_login_changed)
        dlg.exec()

    def logout(self) -> None:
        ret = QMessageBox.question(
            self.window, "退出登录",
            "将清除本应用独立浏览器配置中的登录会话（Cookie 与本地存储），"
            "并删除遗留的明文 Cookie 文件。\n"
            "不会改动你日常使用的 Edge 配置，历史记录与统计数据不受影响。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return
        AuthManager().logout()
        self._last_page_enrichment = None
        self._last_sync_ok = False
        self.set_login_status("已退出登录", False)
        self._toast("已清除本地登录态")

    # -------------------------------------------------------------- 打开网页

    def open_task_link(self, url: str) -> None:
        """双击任务行时用本机浏览器打开该任务的落地页。"""
        if not open_in_browser(url):
            self._toast("打开浏览器失败，请检查是否安装了浏览器")

    def _pending_tasks(self) -> list:
        """今日待办：未完成 + 有落地页 + **能拿到积分**。"""
        day = day_str()
        return pending_activity_links(self.store.tasks_of_day(day))

    def _start_open_queue(self, items) -> None:
        self._opener.start(list(items))
        self.window.update_running_state()

    def _gap_seconds(self) -> float:
        return random_gap(5, 10)

    @staticmethod
    def _next_sync_delay(interval: int) -> timedelta:
        """自动刷新周期也带毫秒级随机抖动，不留固定间隔。"""
        jitter_s = round(__import__("random").uniform(-0.25, 0.25), 3)
        return timedelta(minutes=interval, seconds=jitter_s)

    def _on_waiting(self, next_name: str, gap: float) -> None:
        """刚排上队，毫秒间隔写进日志；状态行只显示当前进度。"""
        total = self._opener.total
        done = self._opener.opened_count
        self._log(f"已打开 {done} 项，共 {total} 项；"
                  f"{ms_text(gap)} 秒后打开：{next_name}")
        self._set_open_progress(
            f"正在打开任务页，第 {done} 项，共 {total} 项")
        self.window.update_running_state()

    def _on_opened(self, name: str, index: int, total: int) -> None:
        self._log(f"已打开 {index}/{total}：{name}")

    def _on_open_failed(self, name: str, url: str) -> None:
        self._log(f"打开任务页失败：{name}（{url}）")

    def _on_countdown(self, next_name: str, left: float, done: int,
                      total: int) -> None:
        """毫秒倒计时留在日志；状态栏只显示一句简洁进度。"""
        self._log(f"{ms_text(left)} 秒后打开：{next_name}")
        self._set_open_progress(
            f"正在打开任务页，第 {done} 项，共 {total} 项")

    def _on_open_finished(self, total: int) -> None:
        self.window.update_running_state()
        if total:
            self._set_open_progress(f"已打开 {total} 个任务页")
            self._toast(f"已逐个打开 {total} 个任务页，请在浏览器里手动完成")
        else:
            self._set_open_progress("任务页打开失败")
            self._toast("任务页打开失败，请检查系统默认浏览器设置")

    def _on_open_stopped(self, count: int) -> None:
        self.window.update_running_state()
        self._set_open_progress("已停止打开任务页")
        self._toast(f"已停止打开，共打开 {count} 个")

    def _set_open_progress(self, text: str) -> None:
        if self.window is not None:
            self.window.set_status_message(text)

    # ------------------------------------------------------------------ 杂项

    def _toast(self, message: str, *, severe: bool = False) -> None:
        """消息通知总闸门。

        关闭「消息通知」后，跨天、早晚提醒、积分变化、设置已保存、任务页
        打开进度等一律只写运行日志，不再发系统消息；``severe=True`` 的
        同步/登录失败仍照常提醒，避免用户对着旧数据不知情。
        """
        if not severe and not self.messages_enabled():
            self._log(message)
            return
        self.notifier.notify(window_title(), message,
                             timeout_ms=10000 if severe else 8000)

    def _log(self, message: str) -> None:
        """日志是启动期的总闸门，绝不能因为控制台编码不支持中文而中断。

        同时写进当前周的唯一日志：同步失败、自动运行统计、定时触发等控制器
        状态此前只出现在控制台，排查时完全看不到。落盘失败
        不能影响业务，也不影响控制台输出。
        """
        line = f"[{datetime.now():%H:%M:%S}] {message}"
        try:
            print(line, flush=True)
        except UnicodeEncodeError:
            # 入口 __main__.py 已把流改成 backslashreplace；这里是双重保险，
            # 覆盖 stdout 被别的运行方式替换、且没有 reconfigure 的情况。
            try:
                out = sys.stdout
                enc = getattr(out, "encoding", None) or "ascii"
                out.write(line.encode(enc, "backslashreplace").decode(enc) + "\n")
                out.flush()
            except Exception:
                pass
        except (OSError, ValueError):
            pass
        try:
            debug_log.info("app", message)
        except Exception:
            pass

    def _daily_housekeeping(self) -> None:
        """每天一次：删旧日志/导出包/浏览器快照 + 回收空闲内存。

        运行几周后最大的内存占用来自：已结束但没被回收的 QThread 引用、
        Qt 的位图缓存，以及 Python 里跨天累积的临时对象。这里显式收口，
        日志与 zip 的磁盘上限由 housekeeping / debug_log 各自保证。
        """
        removed = housekeeping.daily_housekeeping()
        # 完成的 worker 本应由 _forget_worker 移除；这里兜底，防止异常路径
        # 泄漏 QThread 对象。正在运行的线程一律保留。
        self._workers[:] = [w for w in self._workers
                            if not hasattr(w, "isRunning") or w.isRunning()]
        try:
            from PySide6.QtGui import QPixmapCache

            QPixmapCache.clear()
        except Exception:
            pass
        gc.collect()
        debug_log.info("housekeeping", "每日资源回收完成",
                       logs=removed["logs"], exports=removed["exports"],
                       profiles=removed["profiles"],
                       workers=len(self._workers))

    def _forget_worker(self, worker) -> None:
        if worker in self._workers:
            self._workers.remove(worker)
        if self._pending_sleep and not self._is_busy():
            QTimer.singleShot(0, self.sleep_today)

    def save_settings(self, data: dict) -> bool:
        """集中处理持久化错误，防止界面误报“保存成功”。"""
        try:
            return self.settings.update(data)
        except (OSError, TypeError, ValueError) as exc:
            self._log(f"保存设置失败：{exc}")
            if self.window is not None:
                QMessageBox.warning(self.window, "设置未保存", f"无法保存设置：\n{exc}")
            return False

    def apply_settings(self, data=None) -> None:
        """界面变化后立即落盘；仅重排受影响的计时器。"""
        if self.window is None:
            return
        manual = not isinstance(data, dict)
        if manual:  # “保存设置”按钮也使用同一条逻辑
            data = self.window.account.collect()
        data = dict(data)
        previous = self.settings.as_dict()
        old_autostart = autostart.is_enabled()
        requested_autostart = bool(data.get("launch_at_login", old_autostart))
        autostart_changed = requested_autostart != old_autostart
        if autostart_changed:
            try:
                if not autostart.set_enabled(requested_autostart):
                    raise OSError("系统不允许更新自启动项")
                if autostart.is_enabled() != requested_autostart:
                    raise OSError("系统未确认自启动更改")
            except Exception as exc:
                self._log(f"设置开机自启动失败：{exc}")
                actual = autostart.is_enabled()
                data["launch_at_login"] = actual
                self.window.account.set_autostart(actual)
                QMessageBox.warning(self.window, "开机自启动未生效", str(exc))
        changed = self.save_settings(data)
        if not changed:
            # 保存失败后把系统自启动还原，避免设置与 OS 状态不一致。
            if autostart_changed and self.settings.get("launch_at_login") != autostart.is_enabled():
                autostart.set_enabled(old_autostart)
                self.window.account.set_autostart(old_autostart)
            if manual and all(previous.get(k) == value for k, value in data.items()):
                self._toast("设置已保存")
            return
        interval = int(data.get("sync_interval_minutes") or 0)
        if interval != previous.get("sync_interval_minutes"):
            self._next_sync = (datetime.now() + self._next_sync_delay(interval)
                               if interval else None)
        for key, marker in (("remind_time", "morning"),
                            ("evening_remind_time", "evening")):
            if data.get(key) != previous.get(key):
                self._fired.discard(marker)
        # 已触发的时间保留到次日，即使用户调整设置也不能重复执行同一时刻。
        # 其他设置均由使用方实时读取，无需重启或重新创建定时器。
        # 托盘运行是例外：需要真的创建/销毁系统托盘图标，立即生效。
        QTimer.singleShot(0, self._apply_tray_mode)  # 内部幂等，开/关都安全
        if manual:
            self._toast("设置已保存")
        if (data.get("sleep_when_all_done") and not previous.get("sleep_when_all_done")
                and self._all_done()):
            QTimer.singleShot(0, self.sleep_today)

    def _is_busy(self) -> bool:
        return bool((self.window is not None and self.window.runner.is_running())
                    or self.activity_running() or getattr(self, "_syncing", False)
                    or self._opener.running
                    or any(worker.isRunning() for worker in self._workers))

    def sleep_today(self) -> None:
        """不是退出进程：回收窗口/托盘，保留跨天定时器与单实例 IPC。"""
        if not self._all_done():
            self._toast("只有官方任务全部完成后才能休眠；请先同步核验任务")
            return
        if self._is_busy():
            self._pending_sleep = True
            self._log("等待正在运行的操作安全结束后休眠")
            return
        self._pending_sleep = False
        today = datetime.now().date().isoformat()
        if not self.save_settings({"sleep_until_day": today}):
            if self.settings.get("sleep_until_day") != today:
                return
        self._sleep_day = today
        if self.tray is not None:
            self.tray.hide()
            self.tray.setContextMenu(None)
            self.notifier.attach(None)
            self.tray.deleteLater()
            self.tray = None
        if self.window is not None:
            window = self.window
            window.hide()
            self.window = None
            window.deleteLater()
        self._tray_menu = None
        self._tray_title = None
        self._after_sync.clear()
        self._log("已进入低内存休眠，进程继续值守，次日自动恢复托盘")

    def _wake_from_sleep(self, *, show: bool) -> None:
        self._sleep_day = ""
        self._pending_sleep = False
        self._last_points = None
        self.save_settings({"sleep_until_day": ""})
        self._today = datetime.now().date()
        self._fired.clear()
        self._next_sync = None
        self._sync_retry = 0
        # 刚恢复时系统网络 / DNS 常未就绪，500ms 立刻同步几乎必然撞上
        # 超时、429、5xx。给一段宽限，期间 _tick 与 sync_now 都不发自动同步。
        self._wake_grace_until = (datetime.now()
                                  + timedelta(seconds=WAKE_NETWORK_GRACE_SEC))
        interval = int(self.settings.get("sync_interval_minutes") or 0)
        if interval:
            self._next_sync = (self._wake_grace_until
                               + self._next_sync_delay(interval))
        self._ensure_window()
        self._build_tray()
        self._migrate_labels()
        self._prune_zero_tasks()
        self.window.refresh_all()
        if show or self.tray is None:
            self.window.show()
        # 宽限结束后才补一次当前积分；届时仍失败也只会静默退避重试。
        QTimer.singleShot(WAKE_NETWORK_GRACE_SEC * 1000,
                          lambda: self.sync_now(auto=True))
        self._log("已跨天唤醒并恢复托盘")

    def quit(self) -> None:
        """等待正在运行的线程完成，避免退出时销毁运行中的 QThread。"""
        if self.auto_running():
            self._log("退出前先停止自动运行，等待线程安全收尾…")
        self._opener.stop()
        if self.activity_running():
            self._activity_worker.request_stop()
        try:
            if self.window is not None:
                self.window.runner.stop()
                search_busy = self.window.runner.is_running()
            else:
                search_busy = False
        except RuntimeError:
            # 关闭窗口彻底退出时，窗口的 C++ 对象可能先于 quit() 被回收。
            self.window = None
            search_busy = False
        if search_busy or self.activity_running() or any(w.isRunning() for w in self._workers):
            QTimer.singleShot(500, self.quit)
            return
        if self.tray is not None:
            self.tray.hide()
        # 领取窗口由后台 daemon 线程持有：通知它关闭 Edge 并清理临时 profile，
        # 给 1 秒宽限（轮询 0.3 秒一次），避免退出后留下孤儿浏览器进程。
        self._claim_stop.set()
        t = getattr(self, "_claim_thread", None)
        if t is not None and t.is_alive():
            t.join(timeout=1.0)
        # 清掉本账号的运行标记：下次点应用图标才会按「无账号运行」处理。
        try:
            from rewards_assistant.core import instances as _instances
            _instances.clear_running()
        except Exception:
            pass
        app = self.app or QApplication.instance()
        if app is not None:
            app.quit()


def main(argv: Optional[list] = None) -> int:
    argv = list(argv if argv is not None else sys.argv)
    if "--quit" in argv:
        socket = QLocalSocket()
        socket.connectToServer(single_instance_key())
        if socket.waitForConnected(300):
            socket.write(b"quit")
            socket.flush()
            socket.waitForBytesWritten(300)
            return 0
    return Application(argv).run()
