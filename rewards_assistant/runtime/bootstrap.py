# -*- coding: utf-8 -*-
"""启动器：账号扫描、旧布局迁移、再点图标时的行为决策。

只在**不带 ``--instance``** 的启动里运行。本模块不导入数据层、不绑定任何
账号、不构造窗口：读各账号 instance.json 的 running_pid（配合 _pid_alive）
判断是否已有主界面在运行，再决定
拉起哪些进程，随后退出。

数据根目录（如 ``~/.local/share/msrewardsassistant``）下**直接**是若干账号
目录，没有 ``instances/`` 中间层，也没有共享指针文件；「启动默认账号」标记
写在各账号 ``instance.json`` 的 ``is_default`` 字段里。

再点一次应用图标时：

* 已有账号在运行 → 起同一个账号的进程，经单实例 IPC 把窗口唤到前台；
* 没有任何账号在运行 → 起启动默认账号的进程。

主窗口首屏就是账户选择页（与主页、设置页同一个页面栈），不再有独立的
登录页进程；账号存在即可进入。勾了 ``auto_login`` 的账号例外：下次启动
（含开机自启）直接进它自己的主页，不再要求用户再选一次账户；多个账号
都勾了就各自开一个独立窗口。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

APP_NAME = "MSRewardsAssistant"
DEFAULT_INSTANCE = "default"
INSTANCE_META = "instance.json"
DEFAULT_META_FLAG = "is_default"
_SINGLE_KEY = "MSRewardsAssistant_SingleInstance_v1"

# 旧版共享文件 / 容器，迁移时要单独处理，不能当成账号数据搬进 default/
_LEGACY_CONTAINER = "instances"
_LEGACY_POINTER = "default_instance.json"

# 旧版把默认账号的数据直接放在数据根目录，只会有下面这些条目。
# 账号目录名是任意 slug，不在表里，因此不会被误判成散落数据。
_LEGACY_DEFAULT_FILES = frozenset({
    "rewards.db", "rewards.db-wal", "rewards.db-shm",
    "settings.json", "session_cookies.bin", "last_sync.json",
    "run.log", "debug.log", "search_actions.jsonl", "cookies.txt",
})
_LEGACY_DEFAULT_DIRS = frozenset({"browser_profile", "cache"})
_LEGACY_PROFILE_PREFIXES = ("automation_edge_profile_", "claim_edge_profile_")


def _is_legacy_default_item(p: Path) -> bool:
    """是否旧版「根目录即 default 数据目录」留下的条目。"""
    if p.name in _LEGACY_DEFAULT_FILES or p.name in _LEGACY_DEFAULT_DIRS:
        return True
    return any(p.name.startswith(x) for x in _LEGACY_PROFILE_PREFIXES)


def root_path() -> Path:
    """数据根目录（纯计算，不 mkdir —— 启动器不能产生副作用）。"""
    override = os.environ.get("MS_REWARDS_HOME")
    if override:
        return Path(override)
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", str(home))) / APP_NAME
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    return home / ".local" / "share" / APP_NAME.lower()


def ipc_key(ident: str) -> str:
    """与 ``config.single_instance_key`` 同源；启动器不导入 config。"""
    return _SINGLE_KEY if ident == DEFAULT_INSTANCE else f"{_SINGLE_KEY}_{ident}"


def _write_meta(home: Path, ident: str, label: str,
                is_default: bool = False) -> None:
    home.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": ident,
        "label": label,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    if is_default and ident != DEFAULT_INSTANCE:
        meta[DEFAULT_META_FLAG] = True
    (home / INSTANCE_META).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_meta(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def migrate_layout() -> str:
    """旧布局 → 根目录直接是账号目录；返回 already / migrated / none。

    需要同时兼容两代旧布局：

    * 更早版本：根目录**就是** default 的数据目录（`rewards.db` / `debug.log`
      / `browser_profile/` …），其它账号在 `instances/<id>/`；
    * 中间版本：`instances/<id>/`（含 default）+ 根目录 `default_instance.json`。

    搬迁全部是同分区 rename，凭证、积分历史、日志、profile 原样保留；
    指针文件里的默认账号转成对应 `instance.json` 的 `is_default` 标记后删除。
    """
    root = root_path()
    if not root.is_dir():
        return "none"                          # 全新安装：零副作用
    default_home = root / DEFAULT_INSTANCE
    container = root / _LEGACY_CONTAINER
    pointer = root / _LEGACY_POINTER
    has_container = container.is_dir()
    has_pointer = pointer.is_file()
    # 根目录散落的旧 default 数据。**只认已知条目**：多账号并发启动时，
    # 某个账号目录可能刚 mkdir、还没来得及写 instance.json，绝不能把它
    # 当成「旧 default 的散落数据」搬进 default/——那会凭空造出幽灵账号
    # 并把当前账号的 cache / 状态库搬错位置。
    scattered = []
    try:
        for p in sorted(root.iterdir()):
            if p.name in (_LEGACY_CONTAINER, _LEGACY_POINTER):
                continue
            if p.is_dir() and (p / INSTANCE_META).is_file():
                continue                      # 已是新布局的账号目录
            if not _is_legacy_default_item(p):
                continue                      # 无 meta 的账号目录，原样留着
            scattered.append(p)
    except OSError:
        scattered = []
    container_children = []
    if has_container:
        try:
            container_children = [p for p in container.iterdir() if p.is_dir()]
        except OSError:
            pass
    if not has_pointer and not scattered and not container_children:
        # 全新空目录 / 只剩一个空的旧容器：零副作用，不凭空造账号。
        if has_container:
            try:
                if not any(container.iterdir()):
                    container.rmdir()
            except OSError:
                pass
        return ("already" if (default_home / INSTANCE_META).is_file()
                else "none")

    preferred = DEFAULT_INSTANCE
    if has_pointer:
        obj = _read_meta(pointer)
        candidate = str(obj.get("id") or "")
        if candidate and (candidate == DEFAULT_INSTANCE
                          or (container / candidate / INSTANCE_META).is_file()
                          or (root / candidate / INSTANCE_META).is_file()):
            preferred = candidate

    moved = 0

    # ① 先把 instances/<id>/ 整体上移一层。**必须早于** default_home.mkdir()：
    # 旧布局里 instances/default/ 也要上移，若提前建好 root/default，
    # 「目标已存在」会把它整个跳过，默认账号的积分库就丢了。
    if has_container:
        try:
            children = sorted(p for p in container.iterdir() if p.is_dir())
        except OSError:
            children = []
        for p in children:
            dest = root / p.name
            if dest.exists():
                continue
            try:
                shutil.move(str(p), str(dest))
                moved += 1
            except OSError:
                pass
        # 容器里若还有残留文件（一般不会），不动；空目录才删
        try:
            if not any(container.iterdir()):
                container.rmdir()
        except OSError:
            pass

    # ② 再把根目录散落的旧 default 数据搬进 default/（不覆盖已有 meta）
    default_home.mkdir(parents=True, exist_ok=True)
    for p in scattered:
        dest = default_home / p.name
        if dest.exists():
            continue
        try:
            shutil.move(str(p), str(dest))
            moved += 1
        except OSError:
            pass

    # ③ 补 meta + 把指针转成 is_default 标记
    meta_path = default_home / INSTANCE_META
    meta = _read_meta(meta_path)
    if not meta.get("id"):
        meta = {"id": DEFAULT_INSTANCE, "label": "默认环境",
                "created": datetime.now().isoformat(timespec="seconds")}
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        moved += 1
    if has_pointer:
        if preferred != DEFAULT_INSTANCE:
            target_meta = root / preferred / INSTANCE_META
            if target_meta.is_file():
                obj = _read_meta(target_meta)
                obj[DEFAULT_META_FLAG] = True
                target_meta.write_text(
                    json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
        try:
            pointer.unlink()
        except OSError:
            pass
        moved += 1
    return "migrated" if moved else "already"


def ensure_first() -> str | None:
    """根目录已存在但一个账号都没有时，补建 ``default``。返回新建的 id。"""
    root = root_path()
    if not root.is_dir():
        return None
    if any(d.is_dir() and (d / INSTANCE_META).is_file()
           for d in root.iterdir()):
        return None
    home = root / DEFAULT_INSTANCE
    if (home / INSTANCE_META).is_file():
        return None
    _write_meta(home, DEFAULT_INSTANCE, "默认环境")
    return DEFAULT_INSTANCE


def read_accounts() -> list[dict]:
    """扫描根目录下的账号目录；启动默认账号（is_default）排在最前。"""
    root = root_path()
    out: list[dict] = []
    if not root.is_dir():
        return out
    try:
        dirs = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        dirs = []
    for d in dirs:
        meta = d / INSTANCE_META
        if not meta.is_file():
            continue
        obj = _read_meta(meta)
        out.append({
            "id": str(obj.get("id") or d.name),
            "label": str(obj.get("label") or d.name)[:24],
            "order": obj.get("order"),
            "is_default": bool(obj.get(DEFAULT_META_FLAG, False)),
            "auto_login": bool(obj.get("auto_login", False)),
            "created": str(obj.get("created") or ""),
            "home": d,
        })
    preferred = next((a["id"] for a in out if a["is_default"]), None)
    if not preferred or not any(a["id"] == preferred for a in out):
        preferred = DEFAULT_INSTANCE if any(a["id"] == DEFAULT_INSTANCE for a in out) \
            else (out[0]["id"] if out else DEFAULT_INSTANCE)
    out.sort(key=lambda a: (0 if a["id"] == preferred else 1,
                            a["created"], a["id"]))
    return out


def _pid_alive(pid: int) -> bool:
    """跨平台判断进程是否还活着；只用标准库，不引入额外依赖。"""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        kernel.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def any_account_running(accounts: list[dict] | None = None) -> bool:
    """是否已有账号主界面在运行：读各账号 instance.json 里的 running_pid。

    账号进程启动成功后把自己的 pid 写进自己的 meta，退出时清掉；崩溃
    残留由 ``_pid_alive`` 兜底。零新增文件、零 Qt 副作用，启动器可以保持
    纯标准库，也不会抢占 QApplication 的创建时机。
    """
    accounts = accounts if accounts is not None else read_accounts()
    for a in accounts:
        meta = _read_meta(a["home"] / INSTANCE_META)
        try:
            pid = int(meta.get("running_pid") or 0)
        except (TypeError, ValueError):
            continue
        if _pid_alive(pid):
            return True
    return False


def running_account_id(accounts: list[dict] | None = None) -> str | None:
    """返回最近启动且仍在运行的账号 id（没有则 None）。

    所有账号地位相同：不再按「启动默认账号」的排序优先返回，否则再点应用
    图标永远只会唤醒默认账号，用户刚进入的其它账号反而被晾在一边。
    """
    accounts = accounts if accounts is not None else read_accounts()
    live = []
    for a in accounts:
        meta = _read_meta(a["home"] / INSTANCE_META)
        try:
            pid = int(meta.get("running_pid") or 0)
        except (TypeError, ValueError):
            continue
        if _pid_alive(pid):
            live.append((str(meta.get("running_since") or ""), str(a["id"])))
    if not live:
        return None
    live.sort(reverse=True)
    return live[0][1]


def plan(explicit: str | None = None, running: bool | None = None) -> dict:
    """决定本次启动要做什么。

    * 显式 ``--instance``：不参与启动器，由调用方直接固定该账号；
    * 已有账号在运行 → 起同一个账号的进程，经 IPC 唤醒它的窗口；
    * 否则若有账号勾了 ``auto_login`` → 起这些账号，并带 ``--enter`` 让它们
      直接进自己的主页，不再把账户选择页又显示一遍；
    * 否则 → 起启动默认账号的进程，显示账户选择页。

    ``enter`` 只由「自动登录」触发；开机自启命令自己固定账号并带
    ``--enter``，不经过这里。
    """
    if explicit:
        return {"mode": "instance", "id": explicit, "spawn": []}
    migrate_layout()
    ensure_first()
    accounts = read_accounts()
    if running is None:
        running = any_account_running(accounts)
    if running:
        target = running_account_id(accounts)
        if not target:
            target = next((a["id"] for a in accounts if a["is_default"]), None)
        if not target:
            target = accounts[0]["id"] if accounts else DEFAULT_INSTANCE
        return {"mode": "launcher", "spawn": [target], "enter": False}

    auto = [a["id"] for a in accounts if a["auto_login"]]
    if auto:
        return {"mode": "launcher", "spawn": auto, "enter": True}

    target = next((a["id"] for a in accounts if a["is_default"]), None)
    if not target:
        target = accounts[0]["id"] if accounts else DEFAULT_INSTANCE
    return {"mode": "launcher", "spawn": [target], "enter": False}


def spawn(ident: str, enter: bool = False) -> bool:
    """拉起一个绑定该账号的进程；``enter`` 让它跳过账户选择页直接进主页。"""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--instance", ident]
    else:
        cmd = [sys.executable, "-m", "rewards_assistant", "--instance", ident]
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
