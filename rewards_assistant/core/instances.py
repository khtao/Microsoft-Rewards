# -*- coding: utf-8 -*-
"""账号（环境）管理：列出、创建、删除、重命名、排序、启动独立进程。

所有账号**地位完全相同**：数据根目录下直接是若干账号目录（``<id>/``），
包括 ``default``；没有 ``instances/`` 中间层，也没有共享指针文件——启动
默认账号的标记写在各账号自己的 ``instance.json`` 里。因此默认账号也能
整体删除，删除不会影响其它账号。

一个进程只绑定一个账号（``config.instance_id()``）。每个账号有独立的：

* ``rewards.db``（积分历史、任务、定时计划、设置、同步状态、缓存、凭证）
* ``browser_profile/``（登录窗口的 Playwright profile）
* ``debug.log``（唯一运行日志）/ 自动化快照目录 / XDG 缓存
* 单实例 IPC key、Windows AppUserModelID、开机自启项

``instance.json`` 额外保存昵称 ``label``、头像 ``icon`` / ``color``、显示
``order`` 与按账户的 ``auto_login`` 标记。账户选择页直接放在主窗口里
（与主页、设置页同一个页面栈），账号存在即可进入，不做同步门；勾了自动
登录的账号在下次启动 / 开机自启时直接进自己的主页，不再要求再选一次。

「切换 / 新建账号」不会在当前进程里改绑账号（那样会污染已经打开的数据库、
凭证和托盘状态），而是启动一个带 ``--instance <id>`` 的全新进程。
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from rewards_assistant.core import autostart
from rewards_assistant.core.config import (
    DEFAULT_INSTANCE, INSTANCE_META, autostart_name, instance_home,
    instance_id, instance_label, instance_meta_path, instances_root,
    atomic_write_json, normalize_instance_id, preferred_default_id,
    set_preferred_default,
    single_instance_key, window_title,
)

MAX_INSTANCES = 12

ICONS: Tuple[str, ...] = ("person", "briefcase", "leaf", "heart", "star")
COLORS: Tuple[str, ...] = ("blue", "purple", "green", "red", "orange")


def _read_meta(ident: str) -> dict:
    try:
        obj = json.loads(instance_meta_path(ident).read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _write_meta(ident: str, meta: dict) -> None:
    """原子写：启动器可能在另一个进程同时扫描这个文件。"""
    atomic_write_json(instance_home(ident) / INSTANCE_META, meta)


def ensure_current_meta(ident: str | None = None) -> Dict[str, object]:
    """保证当前（或指定）账号有 ``instance.json``；返回它的条目。"""
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    meta = _read_meta(name)
    if meta.get("id"):
        return _entry(name)
    meta = {
        "id": name,
        "label": instance_label(name),
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    _write_meta(name, meta)
    return _entry(name)


def _entry(ident: str) -> Dict[str, object]:
    meta = _read_meta(ident)
    label = (str(meta.get("label") or "").strip()[:24]
             or instance_label(ident))
    preferred = preferred_default_id() == ident
    current = ident == instance_id()
    order = meta.get("order")
    icon, color = account_appearance(ident)
    return {
        "id": ident,
        "label": label,
        "home": instance_home(ident),
        "created": str(meta.get("created") or ""),
        "order": order if isinstance(order, int) else None,
        "icon": icon,
        "color": color,
        # 兼容字段：所有账号都是「内置」的，不再有不可删的根目录特权
        "is_default": ident == DEFAULT_INSTANCE,
        "is_builtin_default": ident == DEFAULT_INSTANCE,
        "is_preferred_default": preferred,
        "auto_login": bool(meta.get("auto_login", False)),
        "current": current,
        # 任何当前窗口正在使用的账号都能删，包括 default
        "can_delete": bool(current),
        "can_set_default": bool(not preferred),
        "title": window_title() if current else label,
        "ipc_key": single_instance_key(ident),
        "autostart_name": autostart_name() if current else
                          ("MSRewardsAssistant" if ident == DEFAULT_INSTANCE
                           else f"MSRewardsAssistant_{ident}"),
    }


def list_instances() -> List[Dict[str, object]]:
    """扫描数据根目录下的账号目录；写过 ``order`` 的按它排，否则按创建顺序。"""
    out: List[Dict[str, object]] = []
    root = instances_root()                # = 数据根目录，下面直接是账号
    try:
        dirs = sorted((d for d in root.iterdir() if d.is_dir()),
                      key=lambda d: (len(d.name), d.name))
    except OSError:
        dirs = []
    for d in dirs:
        ident = normalize_instance_id(d.name)
        if ident != d.name or ident == "instances":
            continue                      # 跳过非法目录名 / 旧容器残留
        if not (d / INSTANCE_META).is_file():
            continue                      # 不是由本应用创建的账号
        out.append(_entry(ident))
    # 用户调整过顺序 → 所有账号都有 order，完全按它排；否则保持历史行为：
    # 启动默认账号优先，其余按创建时间。混合状态不会出现（排序动作会给
    # 每个账号都写齐 order）。
    if out and all(isinstance(e["order"], int) for e in out):
        out.sort(key=lambda e: int(e["order"]))
    else:
        out.sort(key=lambda e: (
            0 if e["is_preferred_default"] else 1,
            str(e["created"]), str(e["id"])))
    return out


def account_appearance(ident: str) -> Tuple[str, str]:
    """账号头像的图形与配色；没设置过时按 id 稳定分配，不写盘。"""
    meta = _read_meta(ident)
    icon, color = str(meta.get("icon") or ""), str(meta.get("color") or "")
    h = sum(ord(ch) for ch in ident)
    if icon not in ICONS:
        icon = ICONS[h % len(ICONS)]
    if color not in COLORS:
        color = COLORS[(h // 3) % len(COLORS)]
    return icon, color


def account_points(ident: str) -> Tuple[Optional[int], Optional[int]]:
    """只读另一个账号的积分摘要：``(可用积分, 今日积分)``，读不到为 None。

    用只读 URI 打开，绝不因为「列表上想看一眼」就替别的账号建库或写盘。
    """
    path = instance_home(ident) / "rewards.db"
    if not path.is_file():
        return (None, None)
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT available_points FROM daily "
                "WHERE available_synced_at IS NOT NULL "
                "ORDER BY day DESC LIMIT 1").fetchone()
            available = int(row[0]) if row else None
            t = conn.execute(
                "SELECT today_points, points_earned FROM daily WHERE day = ?",
                (date.today().isoformat(),)).fetchone()
            today = (int(t[0]) if t and t[0] is not None
                     else (int(t[1]) if t else None))
        finally:
            conn.close()
        return (available, today)
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return (None, None)


def account_status(ident: str) -> Dict[str, bool]:
    """只读判断账号的「初始化 / 运行 / 登录」三态，绝不建库、绝不写盘。

    * ``initialized``：它自己的 ``rewards.db`` 是否已存在（从没打开过就是 False）；
    * ``running``：已初始化且该账号的主界面进程还活着；
    * ``logged_in``：统一状态库的 kv[credentials] 里有密文，或旧版独立凭证
      文件仍在。只看「有没有」，不解密、不联网、不发同步请求。

    账户页据此显示「运行中 / 未运行」与「已登录 / 未登录」两组短状态。
    """
    from rewards_assistant.core import credentials, state  # 延迟导入避免环

    home = instances_root() / normalize_instance_id(ident)
    db = home / "rewards.db"
    initialized = db.is_file()
    logged_in = False
    if initialized:
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                row = conn.execute(
                    "SELECT length(value) FROM kv WHERE key = ?",
                    (state.K_CREDENTIALS,)).fetchone()
                logged_in = bool(row and row[0]
                                 and int(row[0]) > len(credentials.MAGIC) + 1)
            finally:
                conn.close()
        except (OSError, sqlite3.Error, TypeError, ValueError):
            pass                              # 没有 kv 表 / 库被占用都视为未登录
    if not logged_in:
        try:
            legacy = home / credentials.FILENAME
            logged_in = (legacy.is_file()
                         and legacy.stat().st_size > len(credentials.MAGIC) + 1)
        except OSError:
            pass
    return {
        "initialized": initialized,
        "running": initialized and instance_running(ident),
        "logged_in": logged_in,
    }


def account_summaries() -> List[Dict[str, object]]:
    """账户选择页的数据源：账号元信息 + 积分摘要 + 三态状态。"""
    out = list_instances()
    for e in out:
        available, today = account_points(str(e["id"]))
        e["available"] = available
        e["today"] = today
        e.update(account_status(str(e["id"])))
    return out


def auto_login_enabled(ident: str | None = None) -> bool:
    """该账号是否勾了「自动登录」；不传 id 时指当前进程绑定的账号。"""
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    return bool(_read_meta(name).get("auto_login", False))


def set_auto_login(ident: str | None, enabled: bool) -> Dict[str, object]:
    """按账户写自动登录标记；只动它自己的 instance.json，不影响其它账号。"""
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    meta = _read_meta(name)
    meta.setdefault("id", name)
    meta.setdefault("created", datetime.now().isoformat(timespec="seconds"))
    meta["auto_login"] = bool(enabled)
    _write_meta(name, meta)
    return _entry(name)


def auto_login_ids() -> List[str]:
    """所有勾了自动登录的账号，按账户列表顺序；开机 / 手动启动都要用。"""
    return [str(e["id"]) for e in list_instances()
            if bool(e.get("auto_login"))]


def rename_instance(ident: str, label: str) -> Dict[str, object]:
    """改昵称；只写自己的 instance.json，不动积分或凭证。"""
    name = normalize_instance_id(ident)
    meta = _read_meta(name)
    meta.setdefault("id", name)
    meta.setdefault("created", datetime.now().isoformat(timespec="seconds"))
    meta["label"] = str(label).strip()[:24] or instance_label(name)
    _write_meta(name, meta)
    return _entry(name)


def set_account_appearance(ident: str, icon: str, color: str) -> Dict[str, object]:
    name = normalize_instance_id(ident)
    meta = _read_meta(name)
    meta.setdefault("id", name)
    meta.setdefault("created", datetime.now().isoformat(timespec="seconds"))
    meta["icon"] = icon if icon in ICONS else ICONS[0]
    meta["color"] = color if color in COLORS else COLORS[0]
    _write_meta(name, meta)
    return _entry(name)


def move_account_to(ident: str, index: int) -> bool:
    """把账号拖到列表的绝对位置；给所有账号写齐 order 后完全按它排。

    ``index`` 是**移除被拖账号之后**的插入下标，由账户页按落点相对各卡片
    的位置算好后传进来。顺序没变化时不写盘，避免每次无效拖放都改一批 meta。
    """
    name = normalize_instance_id(ident)
    ids = [str(e["id"]) for e in list_instances()]
    if name not in ids:
        return False
    ids.remove(name)
    target = max(0, min(int(index), len(ids)))
    ids.insert(target, name)
    if ids == [str(e["id"]) for e in list_instances()]:
        return False
    for n, x in enumerate(ids):
        meta = _read_meta(x)
        meta.setdefault("id", x)
        meta.setdefault("created", datetime.now().isoformat(timespec="seconds"))
        meta["order"] = n
        _write_meta(x, meta)
    from rewards_assistant.core import config
    config._preferred_default_for.cache_clear()
    return True


def mark_running(ident: str | None = None, pid: int | None = None) -> None:
    """主界面启动成功后把本进程 pid 写进当前账号的 instance.json。"""
    import os
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    meta = _read_meta(name)
    meta.setdefault("id", name)
    meta.setdefault("label", instance_label(name))
    meta.setdefault("created", datetime.now().isoformat(timespec="seconds"))
    meta["running_pid"] = int(pid if pid is not None else os.getpid())
    meta["running_since"] = datetime.now().isoformat(timespec="seconds")
    _write_meta(name, meta)


def clear_running(ident: str | None = None) -> None:
    """正常退出时清掉运行标记；幂等，异常也不打断退出流程。"""
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    meta = _read_meta(name)
    if "running_pid" not in meta and "running_since" not in meta:
        return
    meta.pop("running_pid", None)
    meta.pop("running_since", None)
    try:
        _write_meta(name, meta)
    except OSError:
        pass


def next_instance_label(lang: str = "zh") -> tuple[str, str]:
    """新建账号一律 ``acct-N``；``default`` 只由启动器在空目录时补建。"""
    existing = {str(e["id"]) for e in list_instances()}
    n = 2
    while f"acct-{n}" in existing:
        n += 1
    return (f"账号 {n}" if lang != "en" else f"Account {n}"), f"acct-{n}"


def create_instance(label: str = "", lang: str = "zh", icon: str = "",
                    color: str = "") -> Dict[str, object]:
    """创建全新独立账号（只建目录与元数据，不启动进程）。"""
    existing = {str(e["id"]) for e in list_instances()}
    if len(existing) >= MAX_INSTANCES:
        raise RuntimeError(f"最多只能创建 {MAX_INSTANCES} 个独立账号")
    auto_label, ident = next_instance_label(lang)
    raw = str(label or "").strip()
    slug = raw.lower()
    if (raw and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", raw)
            and slug not in existing and slug != "instances"
            and slug != DEFAULT_INSTANCE):
        ident = slug
    display = raw[:24] or auto_label
    meta = {
        "id": ident,
        "label": display,
        "created": datetime.now().isoformat(timespec="seconds"),
        "icon": icon if icon in ICONS else "",
        "color": color if color in COLORS else "",
    }
    _write_meta(ident, meta)
    return _entry(ident)


def instance_running(ident: str | None = None) -> bool:
    """该账号是否有主界面进程在运行（纯标准库，删除其它账号前用它把关）。"""
    from rewards_assistant.runtime.bootstrap import _pid_alive

    name = normalize_instance_id(ident) if ident is not None else instance_id()
    meta = _read_meta(name)
    try:
        pid = int(meta.get("running_pid") or 0)
    except (TypeError, ValueError):
        return False
    return _pid_alive(pid)


def launch_command(ident: str) -> List[str]:
    """启动另一个账号进程的命令行（frozen EXE / 源码两种形态都支持）。"""
    name = normalize_instance_id(ident)
    if getattr(sys, "frozen", False):
        return [sys.executable, "--instance", name]
    return [sys.executable, "-m", "rewards_assistant", "--instance", name]


def launch_instance(ident: str, minimized: bool = False,
                    enter: bool = False) -> bool:
    """启动独立进程；失败返回 False，由界面提示，绝不抛异常打断当前账号。

    ``enter=True`` 让新进程跳过账户选择页直接进入该账号主页：用户已经
    在账户选择页选定了账号，或该账号勾了自动登录 / 正随系统自启，
    都不该再被要求点第二次「进入账户」。账号存在即可进入，没有登录门。
    """
    cmd = launch_command(ident)
    if minimized:
        cmd.append("--minimized")
    if enter:
        cmd.append("--enter")
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, close_fds=True)
    if sys.platform == "win32":
        kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP |
                                   subprocess.DETACHED_PROCESS)
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
        return True
    except OSError:
        return False


def set_default_instance(ident: str) -> Dict[str, object]:
    """把某个账号设为启动默认；标记只写各账号自己的 instance.json。"""
    name = set_preferred_default(ident)
    return _entry(name)


def delete_instance(ident: str) -> Dict[str, object]:
    """删除账号的整个数据目录；默认账号、当前账号同样可删。

    只删 ``<数据根>/<id>/``，绝不碰其它账号。删除当前账号时顺手关掉它
    的开机自启项；若带 ``is_default`` 标记，删后把标记转给剩余第一个。
    """
    name = normalize_instance_id(ident)
    home = instances_root() / name          # 不 mkdir：目录不存在就直接报错
    root = instances_root()
    if home.parent != root or not (home / INSTANCE_META).is_file():
        raise ValueError("账号目录无效，未删除任何文件")
    is_current = name == instance_id()
    # 所有账号地位相同：别的账号正在运行时不能从本窗口把它的目录删掉，
    # 否则那个进程的数据层会被抽空。先让用户关掉它的窗口。
    if not is_current and instance_running(name):
        raise ValueError("该账户正在运行，请先关闭它的窗口")
    if is_current:
        try:
            if autostart.is_enabled():
                autostart.set_enabled(False)
        except Exception:
            pass                              # 自启动项清理失败不阻断删除
    shutil.rmtree(home)
    if preferred_default_id() == name:
        # 默认标记本来就在被删账号自己的 instance.json 里，随目录一起消失；
        # 重新给剩余账号里的第一个打标记即可，无需任何根目录共享文件。
        from rewards_assistant.core import config
        config._preferred_default_for.cache_clear()
        remaining = [str(e["id"]) for e in list_instances()
                     if str(e["id"]) != name]
        if remaining:
            set_preferred_default(remaining[0])
    return {"id": name, "home": home, "deleted": True,
            "is_current": is_current}
