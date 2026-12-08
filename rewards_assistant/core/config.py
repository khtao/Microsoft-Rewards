"""全局配置与路径管理。

**账号完全独立**：数据根目录（如 ``~/.local/share/msrewardsassistant``）
下**直接**是若干账号目录 ``<id>/``，没有 ``instances/`` 中间层，也没有
共享指针文件。每个账号——包括 ``default``——地位完全相同，独占自己的
``rewards.db``（积分 / 设置 / 凭证 / 同步状态 / 缓存）、``debug.log``、
``browser_profile/``、自动化快照、XDG 缓存、IPC key 与开机自启项，
因此可以登录不同的 Microsoft 账号且互不干扰，也都能整体删除。

一个进程只绑定一个账号（``--instance <id>`` / ``MS_REWARDS_INSTANCE``）。
「启动默认账号」不是指针文件，而是写在对应账号 ``instance.json`` 里的
``is_default`` 标记；账号全被删光时由 ``bootstrap.ensure_first()`` 补建
``default``。旧布局迁移由 ``bootstrap.migrate_layout()`` 在导入数据层前完成。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from functools import lru_cache
import re
from typing import Optional

from rewards_assistant.core import state

APP_NAME = "MSRewardsAssistant"
APP_TITLE = "积分管理助手"
APP_VERSION = "2.4"

# search_panel 允许持久化的键：4 个经典表单项 + 拟人强度档位的 5 项参数。
# round_seconds / gap_seconds 是 [min, max] 区间，随 JSON 存为 list。
SEARCH_PANEL_KEYS = (
    "repeat", "level", "keywords", "keyword_sources",
    "round_seconds", "max_round_seconds", "gap_seconds",
    "enter_rate", "click_prob", "scroll_screens",
)

SYNC_MIN_INTERVAL_SEC = 900        # 自动同步的最短间隔，避免频繁打扰服务端
LOGIN_WINDOW_SECONDS = 300         # 「打开浏览器登录」窗口保持时长


# ---------------------------------------------------------------- 实例标识

ENV_INSTANCE = "MS_REWARDS_INSTANCE"
DEFAULT_INSTANCE = "default"
# 「启动默认账号」不再单独占一个根目录文件：标记写进各账号 instance.json
# 的 is_default 字段，数据根目录下就只剩若干账号目录本身。
DEFAULT_META_FLAG = "is_default"
_SINGLE_KEY = "MSRewardsAssistant_SingleInstance_v1"
_WIN_APP_ID = "Independent.RewardsActivityCompanion"
INSTANCE_META = "instance.json"


def normalize_instance_id(raw) -> str:
    """实例 id 只接受 1~32 位 ASCII slug；其余一律回落默认实例。

    不做「清洗后接受」：中文名、``../`` 路径片段、超长串都应明确拒绝，
    否则用户以为开了新环境，实际却写进了某个意想不到的目录。显示名由
    ``instance.json`` 的 ``label`` 单独保存，可以任意中文。
    """
    s = str(raw or "").strip()
    if not s or len(s) > 32 or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", s):
        return DEFAULT_INSTANCE
    name = s.lower()
    return DEFAULT_INSTANCE if name == "instances" else name


def account_dirs(base: Path) -> list[Path]:
    """数据根目录下直接就是若干账号目录；只认带 instance.json 的。"""
    try:
        return sorted(d for d in base.iterdir()
                      if d.is_dir() and (d / INSTANCE_META).is_file())
    except OSError:
        return []


@lru_cache(maxsize=8)
def _preferred_default_for(base: str) -> str:
    """按数据根目录缓存；默认标记存在各账号 instance.json 的 is_default。"""
    root = Path(base)
    fallback = DEFAULT_INSTANCE
    for d in account_dirs(root):
        try:
            meta = json.loads((d / INSTANCE_META).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(meta, dict) and meta.get(DEFAULT_META_FLAG):
            return normalize_instance_id(d.name)
        if d.name == DEFAULT_INSTANCE:
            fallback = DEFAULT_INSTANCE
    return fallback


def preferred_default_id() -> str:
    """不带 ``--instance`` 时登录页默认选中的账号；无标记回落 default。"""
    return _preferred_default_for(str(base_data_dir()))


def atomic_write_json(path: Path, meta: dict) -> None:
    """原子写 JSON 元数据：config 与 instances 共用，避免两份重复实现。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(str(tmp), str(path))


def set_preferred_default(ident) -> str:
    """把某个账号设为启动默认；标记只写它自己的 instance.json。"""
    name = normalize_instance_id(ident)
    root = base_data_dir()
    target = root / name
    if not (target / INSTANCE_META).is_file():
        raise ValueError("该账号不存在，无法设为默认")
    for d in account_dirs(root):
        try:
            meta = json.loads((d / INSTANCE_META).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(meta, dict):
            continue
        wanted = d.name == name
        if wanted and meta.get(DEFAULT_META_FLAG):
            continue
        if not wanted and not meta.get(DEFAULT_META_FLAG):
            continue
        if wanted:
            meta[DEFAULT_META_FLAG] = True
        else:
            meta.pop(DEFAULT_META_FLAG, None)
        atomic_write_json(d / INSTANCE_META, meta)
    _preferred_default_for.cache_clear()
    return name


def is_preferred_default(ident: str) -> bool:
    return normalize_instance_id(ident) == preferred_default_id()


def instance_id() -> str:
    """当前进程的实例 id（进程启动后不再变化）。

    显式 ``--instance`` / ``MS_REWARDS_INSTANCE`` 优先级最高；否则读启动
    默认环境指针。多开进程一律带显式参数，不会被指针改写。
    """
    explicit = os.environ.get(ENV_INSTANCE)
    if explicit:
        return normalize_instance_id(explicit)
    return preferred_default_id()


def set_instance_id(raw) -> str:
    """入口处设定实例并写入环境变量；必须在导入数据层之前调用。"""
    ident = normalize_instance_id(raw)
    os.environ[ENV_INSTANCE] = ident
    return ident


def is_default_instance(ident: Optional[str] = None) -> bool:
    return (ident if ident is not None else instance_id()) == DEFAULT_INSTANCE


@lru_cache(maxsize=8)
def _home_str(home_env: str | None, userprofile: str | None,
              homedrive: str | None, homepath: str | None) -> str:
    """``Path.home()`` 内部走 ``expanduser``，在热路径上每次算一遍很贵。
    按环境变量组合缓存，测试的 HOME 覆盖仍会自动换 key。"""
    return str(Path.home())


def _current_home() -> str:
    return _home_str(os.environ.get("HOME"), os.environ.get("USERPROFILE"),
                     os.environ.get("HOMEDRIVE"), os.environ.get("HOMEPATH"))


@lru_cache(maxsize=16)
def _base_root(override: str | None, home: str, platform: str,
               localappdata: str | None) -> Path:
    """按环境变量组合缓存根目录：进程内数据目录不变，但测试/多开切换
    ``MS_REWARDS_HOME`` / ``HOME`` 时会自动命中不同 key，不会串值。"""
    if override:
        base = Path(override)
    elif platform == "win32":
        base = Path(localappdata or home) / APP_NAME
    elif platform == "darwin":
        base = Path(home) / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(home) / ".local" / "share" / APP_NAME.lower()
    base.mkdir(parents=True, exist_ok=True)
    return base


def base_data_dir() -> Path:
    """数据根目录；下面直接是若干账号目录，不含任何共享数据文件。"""
    return _base_root(
        os.environ.get("MS_REWARDS_HOME"), _current_home(), sys.platform,
        os.environ.get("LOCALAPPDATA"))


def clear_path_cache() -> None:
    """目录被外部删除 / 重建后强制重新 mkdir；启动链与测试可调用。"""
    _home_str.cache_clear()
    _base_root.cache_clear()
    _instance_home_cached.cache_clear()


@lru_cache(maxsize=64)
def _instance_home_cached(name: str, root: Path) -> Path:
    """数据根目录下**直接**是若干账号目录，没有 instances/ 中间层。

    每个账号（包括 ``default``）地位完全相同，都能整体删除；删除后不会
    影响其它账号，也不会留下指向空目录的指针文件。
    """
    home = root / name
    home.mkdir(parents=True, exist_ok=True)
    return home


def instances_root() -> Path:
    """账号目录的容器 = 数据根目录本身（保留旧函数名供调用方使用）。"""
    return base_data_dir()


def instance_home(ident: Optional[str] = None) -> Path:
    """某个账号独占的数据目录 ``<数据根>/<id>/``。

    传 ident 可查询「别的账号」的目录（不切换当前进程环境），供账号管理
    界面列目录用；不传则用当前进程账号。
    """
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    return _instance_home_cached(name, base_data_dir())


def instance_meta_path(ident: Optional[str] = None) -> Path:
    return instance_home(ident) / INSTANCE_META


def instance_label(ident: Optional[str] = None) -> str:
    """账号昵称；所有实例一律读 ``instance.json`` 的 ``label``，无特权。"""
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    try:
        meta = json.loads(instance_meta_path(name).read_text(encoding="utf-8"))
        label = str(meta.get("label") or "").strip()
        if label:
            return label[:24]
    except (OSError, ValueError, TypeError):
        pass
    return "默认环境" if name == DEFAULT_INSTANCE else name


def window_title() -> str:
    return APP_TITLE if is_default_instance() else f"{APP_TITLE} · {instance_label()}"


def single_instance_key(ident: Optional[str] = None) -> str:
    """QLocalServer 名按实例区分：同环境只开一份，不同环境可并存。"""
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    return _SINGLE_KEY if name == DEFAULT_INSTANCE else f"{_SINGLE_KEY}_{name}"


def win_app_id() -> str:
    name = instance_id()
    return _WIN_APP_ID if name == DEFAULT_INSTANCE else f"{_WIN_APP_ID}.{name}"


def autostart_name() -> str:
    name = instance_id()
    return APP_NAME if name == DEFAULT_INSTANCE else f"{APP_NAME}_{name}"


# ---------------------------------------------------------------- 数据路径
# 下面全部经 ``data_dir()`` 派生，因此旧代码无需改动就自动按实例隔离。

def data_dir() -> Path:
    """当前实例的数据目录；可通过 MS_REWARDS_HOME 覆盖根目录。"""
    return instance_home()


def db_path() -> Path:
    return data_dir() / "rewards.db"


def profile_dir() -> Path:
    """Playwright 持久化用户目录，登录态保存在这里（每个实例独立）。"""
    p = data_dir() / "browser_profile"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _settings_path() -> Path:
    return data_dir() / "settings.json"


def log_path() -> Path:
    """运行日志只有一个文件；保留函数名兼容旧调用点。"""
    return data_dir() / "debug.log"


def search_log_path() -> Path:
    """行为日志并入同一份 debug.log（以 ACTION 前缀行区分），不再单独落盘。"""
    return data_dir() / "debug.log"


def credentials_path() -> Path:
    return data_dir() / "session_cookies.bin"


DEFAULT_SETTINGS = {
    # 自动同步间隔（分钟），0 表示不自动同步
    "sync_interval_minutes": 60,
    "sync_interval_value_minutes": 60,
    # 每日提醒时间（本地时间 HH:MM），空字符串表示关闭
    "remind_time": "09:00",
    "remind_time_value": "09:00",
    # 晚间二次提醒时间，空字符串表示关闭
    "evening_remind_time": "20:30",
    "evening_remind_time_value": "20:30",
    # 当天全部任务完成时是否静默（不再提醒）
    "silent_when_all_done": True,
    # 独立的“自动完成未完成任务”时间表，0~10 个且互不重复。
    # 既有 auto_run_pending/auto_open_time 会在加载时迁移。
    "auto_run_enabled": False,
    "auto_run_times": ["09:00"],
    "auto_run_fired_day": "",
    "auto_run_fired_times": [],
    # 是否随系统启动（Windows 写注册表 / macOS 写 LaunchAgent / Linux 写 autostart）
    "launch_at_login": False,
    # 消息通知总开关（默认开）。关闭后除同步/登录失败等严重错误外，
    # 跨天、早晚提醒、积分变化、设置已保存等一律只写日志、不弹系统消息。
    "messages_enabled": True,
    # 同步后是否弹出通知；与 messages_enabled 同值写入，兼容经典语义。
    "notify_after_sync": True,
    # 托盘运行总开关（默认开）。关闭后不创建托盘图标，关闭窗口即彻底退出。
    "tray_enabled": True,
    # 主窗口关闭时最小化到托盘而不是退出；与 tray_enabled 同值，兼容经典语义。
    "close_to_tray": True,
    # 在官方任务全部完成后低内存休眠：进程仍运行，次日自动恢复托盘。
    "sleep_when_all_done": False,
    "sleep_until_day": "",
    # 趋势图显示天数
    "chart_days": 30,
    "chart_metric": "earned",
    # DEBUG 级别细目日志（唯一 debug.log）：含异常堆栈与上下文；导出时
    # 日常操作级流水。可用环境变量 MS_REWARDS_DEBUG=0 临时关闭细目。
    "debug_log_enabled": True,
    # 账户与设置中拟人搜索区域的全部表单选项（兼容原独立选项卡）。
    "search_panel": {},
}


_TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


def normalize_run_times(times) -> list[str]:
    """验证启动时刻：每天本地 HH:MM；最多 10 个，不允许重复。"""
    if not isinstance(times, (list, tuple)):
        raise ValueError("启动时间必须为列表")
    if len(times) > 10:
        raise ValueError("最多只能设置 10 个启动时间点")
    if any(not isinstance(t, str) or not _TIME_RE.fullmatch(t) for t in times):
        raise ValueError("启动时间必须为 HH:MM（24 小时制）")
    if len(set(times)) != len(times):
        raise ValueError("自动完成任务的启动时间不能重复")
    return sorted(times)


def _copy_defaults(value):
    """按内建容器递归复制设置默认值，标量直接返回。

    DEFAULT_SETTINGS 由标量、字符串列表与一两层嵌套字典组成；只处理
    dict / list / tuple 即可让返回的副本与模块常量完全隔离。
    """
    if isinstance(value, dict):
        return {k: _copy_defaults(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy_defaults(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_copy_defaults(v) for v in value)
    return value


class Settings:
    """JSON 设置存储：合并更新、原子替换、既有版本设置兼容。"""

    def __init__(self) -> None:
        self._data = _copy_defaults(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> None:
        """设置只存「与默认值不同的差异」，默认值由代码提供，不再落盘重复一份。

        读取顺序：``kv[settings]`` → 旧版 ``settings.json``（一次性迁移）→
        全默认。任何一层解析失败都只影响设置这一项，不影响积分库与凭证。
        """
        loaded = state.json_get(state.K_SETTINGS)
        if loaded is None:
            legacy = _settings_path()
            if legacy.exists():
                try:
                    raw = json.loads(legacy.read_text(encoding="utf-8"))
                    loaded = raw if isinstance(raw, dict) else None
                except (OSError, ValueError, TypeError):
                    loaded = None
                if loaded is None:
                    # 损坏文件按约定删掉，回落默认设置
                    try:
                        legacy.unlink()
                    except OSError:
                        pass
                    state._note("旧 settings.json 损坏，已删除并改用默认设置")
        if not isinstance(loaded, dict):
            return
        # 已取消浏览器选择，下次保存时自动丢弃废弃字段。
        for obsolete in ("browser_name", "earn_browser_fallback", "streak_rule",
                         "auto_open_gap_min", "auto_open_gap_max"):
            loaded.pop(obsolete, None)
        if isinstance(loaded.get("search_panel"), dict):
            # 老版本高级选项已取消，不再默默影响浏览器行为。
            # 拟人强度档位的 6 项参数随 search_panel 一起持久化。
            loaded["search_panel"] = {
                k: v for k, v in loaded["search_panel"].items()
                if k in SEARCH_PANEL_KEYS}
        # 「后台与通知」拆成「托盘运行 / 消息通知」时的一次性迁移：
        if ("tray_enabled" not in loaded
                and "messages_enabled" not in loaded
                and loaded.get("notify_after_sync") is False
                and loaded.get("silent_when_all_done") is False
                and loaded.get("close_to_tray") is False):
            loaded["tray_enabled"] = False
            loaded["messages_enabled"] = False
        # 从既有的「到点自动运行」开关迁移，保留原有时间。
        if "auto_run_times" not in loaded:
            old_time = loaded.get("auto_open_time") or loaded.get("auto_open_time_value", "09:00")
            loaded["auto_run_times"] = [old_time] if _TIME_RE.fullmatch(str(old_time)) else ["09:00"]
            loaded["auto_run_enabled"] = bool(loaded.get("auto_run_pending", False))
        loaded.pop("auto_open_time", None)
        loaded.pop("auto_open_time_value", None)
        loaded.pop("auto_run_pending", None)
        try:
            loaded["auto_run_times"] = normalize_run_times(loaded["auto_run_times"])
        except ValueError:
            loaded["auto_run_times"] = ["09:00"]
        self._data.update(loaded)

    def _delta(self, data: dict) -> dict:
        """只保留与代码默认值不同的键：不把 DEFAULT_SETTINGS 再抄一份到磁盘。"""
        return {k: v for k, v in data.items()
                if k not in DEFAULT_SETTINGS or DEFAULT_SETTINGS[k] != v}

    def _write(self, data: dict) -> None:
        delta = self._delta(data)
        if state.json_set(state.K_SETTINGS, delta):
            # 迁移完成后旧文件与原子写残留都不再需要
            legacy = _settings_path()
            state.unlink_quiet(legacy, legacy.with_name(legacy.name + ".tmp"))
            return
        # 备选方案：状态库写不进去（磁盘满 / 只读 / 损坏后重建失败），
        # 退回原先的独立 JSON + 原子替换，内存态与界面都不受影响。
        self._write_legacy(data)

    def _write_legacy(self, data: dict) -> None:
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=".settings-", suffix=".tmp", delete=False,
            ) as file:
                temp_name = file.name
                json.dump(data, file, ensure_ascii=False, indent=2)
                file.write("\n")
            os.replace(temp_name, path)
        except OSError:
            pass                       # 两条路都写不进去时保留内存态，不崩
        finally:
            if temp_name and os.path.exists(temp_name):
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass

    def save(self) -> None:
        self._write(self._data)

    def get(self, key: str, default=None):
        return self._data.get(key, DEFAULT_SETTINGS.get(key, default))

    def update(self, changes: dict) -> bool:
        """一次保存多项；无变化不写盘。失败时保留原内存设置。"""
        changes = dict(changes)
        if "auto_run_times" in changes:
            changes["auto_run_times"] = normalize_run_times(changes["auto_run_times"])
        # 不再往设置文件回写已废弃的开关。
        for obsolete in ("auto_run_pending", "earn_browser_fallback", "streak_rule",
                         "auto_open_gap_min", "auto_open_gap_max", "browser_name",
                         "auto_open_time", "auto_open_time_value"):
            changes.pop(obsolete, None)
        if isinstance(changes.get("search_panel"), dict):
            changes["search_panel"] = {
                k: v for k, v in changes["search_panel"].items()
                if k in SEARCH_PANEL_KEYS}
        changed = {k: v for k, v in changes.items()
                   if k not in self._data or self._data[k] != v}
        if not changed:
            return False
        new_data = {**self._data, **changed}
        self._write(new_data)
        self._data = new_data
        return True

    def set(self, key: str, value) -> None:
        self.update({key: value})

    def as_dict(self) -> dict:
        return dict(self._data)
