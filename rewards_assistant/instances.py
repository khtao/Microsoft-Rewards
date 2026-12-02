# -*- coding: utf-8 -*-
"""账号（环境）管理：列出、创建、删除、启动彼此完全独立的实例进程。

所有账号**地位完全相同**：数据根目录下直接是若干账号目录（``<id>/``），
包括 ``default``；没有 ``instances/`` 中间层，也没有共享指针文件——启动
默认账号的标记写在各账号自己的 ``instance.json`` 里。因此默认账号也能
整体删除，删除不会影响其它账号。

一个进程只绑定一个账号（``config.instance_id()``）。每个账号有独立的：

* ``rewards.db``（积分历史、任务、定时计划、设置、同步状态、缓存、凭证）
* ``browser_profile/``（登录窗口的 Playwright profile）
* ``debug.log``（唯一运行日志）/ 自动化快照目录 / XDG 缓存
* 单实例 IPC key、Windows AppUserModelID、开机自启项

``instance.json`` 额外保存账号昵称 ``label`` 与 ``auto_login`` 标记：
启动时凡勾了自动登录的账号，都会被启动器各自拉起一个进程，多个主界面
同时打开；没有自动登录账号时才显示 QQ 风格登录页。

「新建并打开」不会在当前进程里切换账号（那样会污染已经打开的数据库、
凭证和托盘状态），而是**启动一个带 ``--instance <id>`` 的全新进程**。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from typing import Dict, List

from . import autostart
from .config import (
    DEFAULT_INSTANCE, INSTANCE_META, autostart_name, instance_home,
    instance_id, instance_label, instance_meta_path, instances_root,
    normalize_instance_id, preferred_default_id, set_preferred_default,
    single_instance_key, window_title,
)

MAX_INSTANCES = 12


def _read_meta(ident: str) -> dict:
    try:
        obj = json.loads(instance_meta_path(ident).read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _write_meta(ident: str, meta: dict) -> None:
    """原子写：启动器可能在另一个进程同时扫描这个文件。"""
    home = instance_home(ident)
    home.mkdir(parents=True, exist_ok=True)   # 新建账号补 meta 时目录可能刚建
    tmp = home / (INSTANCE_META + ".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(home / INSTANCE_META)


def ensure_current_meta(ident: str | None = None) -> Dict[str, object]:
    """保证当前（或指定）账号有 ``instance.json``；返回它的条目。

    老的 ``--instance xxx`` 手动启动、以及 2.3 之前没有 meta 的 default，
    都在这里补上，账号列表才不会把它们漏掉。
    """
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    meta = _read_meta(name)
    if meta.get("id"):
        return _entry(name)
    meta = {
        "id": name,
        "label": instance_label(name),
        "created": datetime.now().isoformat(timespec="seconds"),
        "auto_login": False,
    }
    _write_meta(name, meta)
    return _entry(name)


def _entry(ident: str) -> Dict[str, object]:
    meta = _read_meta(ident)
    label = (str(meta.get("label") or "").strip()[:24]
             or instance_label(ident))
    preferred = preferred_default_id() == ident
    current = ident == instance_id()
    return {
        "id": ident,
        "label": label,
        "home": instance_home(ident),
        "created": str(meta.get("created") or ""),
        "auto_login": bool(meta.get("auto_login", False)),
        # 兼容字段：所有账号都是「内置」的，不再有不可删的根目录特权
        "is_default": ident == DEFAULT_INSTANCE,
        "is_builtin_default": ident == DEFAULT_INSTANCE,
        "is_preferred_default": preferred,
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
    """扫描 ``instances/``；启动默认账号排第一，其余按创建顺序。

    不再凭空插入 ``default``：账号全被删光时返回空列表，登录页只显示
    「添加账号」。身份锚点是 ``instance.json``，普通目录不算账号。
    """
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
    out.sort(key=lambda e: 0 if e["is_preferred_default"] else 1)
    return out


def mark_running(ident: str | None = None, pid: int | None = None) -> None:
    """主界面启动成功后把本进程 pid 写进当前账号的 instance.json。

    启动器据此判断「是否已有账号在运行」；不用额外的锁文件，也不怕
    QLocalSocket 的平台差异。崩溃残留由 ``bootstrap._pid_alive`` 兜底。
    """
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


def auto_login_enabled(ident: str | None = None) -> bool:
    name = normalize_instance_id(ident) if ident is not None else instance_id()
    return bool(_read_meta(name).get("auto_login", False))


def set_auto_login(ident: str, enabled: bool) -> Dict[str, object]:
    """写账号的「自动登录」标记；只改 meta，不动任何积分或凭证。"""
    name = normalize_instance_id(ident)
    meta = _read_meta(name)
    meta.setdefault("id", name)
    if not str(meta.get("label") or "").strip():
        meta["label"] = instance_label(name)
    meta.setdefault("created", datetime.now().isoformat(timespec="seconds"))
    meta["auto_login"] = bool(enabled)
    _write_meta(name, meta)
    return _entry(name)


def next_instance_label(lang: str = "zh") -> tuple[str, str]:
    """新建账号一律 ``acct-N``；``default`` 只由启动器在空目录时补建。

    这样「账号全被删光」与「用户主动新建」不会抢同一个 id，默认账号被删
    后也不会因为新建而立刻原地复活成同名账号。
    """
    existing = {str(e["id"]) for e in list_instances()}
    n = 2
    while f"acct-{n}" in existing:
        n += 1
    return (f"账号 {n}" if lang != "en" else f"Account {n}"), f"acct-{n}"


def create_instance(label: str = "", lang: str = "zh",
                    auto_login: bool = False) -> Dict[str, object]:
    """创建一个全新独立账号（只建目录与元数据，不启动进程）。

    用户填的是合法 ASCII 名称时，直接拿它当目录名（如 ``work``），这样
    ``msrewardsassistant/`` 下看到的就是账号名称；中文 / 重名 / 非法字符
    回落 ``acct-N``，可读昵称仍存在 ``instance.json`` 的 ``label`` 里。
    """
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
        "auto_login": bool(auto_login),
    }
    _write_meta(ident, meta)
    return _entry(ident)


def launch_command(ident: str) -> List[str]:
    """启动另一个账号进程的命令行（frozen EXE / 源码两种形态都支持）。"""
    name = normalize_instance_id(ident)
    if getattr(sys, "frozen", False):
        return [sys.executable, "--instance", name]
    return [sys.executable, "-m", "rewards_assistant", "--instance", name]


def launch_instance(ident: str, minimized: bool = False,
                    gate: str = "auto") -> bool:
    """启动独立进程；失败返回 False，由界面提示，绝不抛异常打断当前账号。

    账号存在即可进入主界面，因此默认 ``gate="auto"``（不显示登录页、不做
    同步门）；只有启动器在「没有任何自动登录账号」时才显式传 ``login``
    显示 QQ 风格账号选择页。
    """
    cmd = launch_command(ident)
    if gate == "auto":
        cmd.append("--auto-login")
    elif gate == "login":
        cmd.append("--show-login")
    if minimized:
        cmd.append("--minimized")
    # 多开进程必须脱离当前进程：新账号有自己的 QApplication、托盘、数据库。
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


def create_and_launch(lang: str = "zh") -> Dict[str, object]:
    """界面「新建并打开」一键动作：建账号 → 直接起独立进程进主界面。"""
    entry = create_instance(lang=lang)
    entry["launched"] = launch_instance(str(entry["id"]), gate="auto")
    return entry


def set_default_instance(ident: str) -> Dict[str, object]:
    """把某个账号设为启动默认 / 登录页默认选中；指针不改动任何数据。"""
    name = set_preferred_default(ident)
    return _entry(name)


def delete_instance(ident: str) -> Dict[str, object]:
    """删除**当前**账号的整个数据目录；默认账号同样可删。

    只删 ``<数据根>/<id>/``，绝不碰其它账号。删除前关掉该账号的开机
    自启项；若它带 ``is_default`` 标记，删后自动把标记转给剩余账号里的
    第一个。当前进程随后退出，防止 SQLite / 日志把目录原地建回来。
    """
    name = normalize_instance_id(ident)
    if name != instance_id():
        raise ValueError("只能删除当前窗口正在使用的账号")
    home = instance_home(name)
    root = instances_root()
    if home.parent != root or not (home / INSTANCE_META).is_file():
        raise ValueError("账号目录无效，未删除任何文件")
    try:
        if autostart.is_enabled():
            autostart.set_enabled(False)
    except Exception:
        pass                              # 自启动项清理失败不阻断删除
    shutil.rmtree(home)
    if preferred_default_id() == name:
        # 默认标记本来就在被删账号自己的 instance.json 里，随目录一起消失；
        # 重新给剩余账号里的第一个打标记即可，无需任何根目录共享文件。
        from . import config
        config._preferred_default_for.cache_clear()
        remaining = [str(e["id"]) for e in list_instances()
                     if str(e["id"]) != name]
        if remaining:
            set_preferred_default(remaining[0])
    return {"id": name, "home": home, "deleted": True}
