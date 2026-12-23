# -*- coding: utf-8 -*-
"""启动器：账号扫描、旧布局迁移、再点图标时的行为决策。

只在**不带 ``--instance``** 的启动里运行。本模块不导入数据层、不绑定任何
账号、不构造窗口：读各账号 instance.json 的 running_pid（配合 _pid_alive）
判断是否已有主界面在运行，再决定
拉起哪些进程，随后退出。

数据根目录（如 ``~/.local/share/msrewardsassistant``）下**直接**是若干账号
目录，没有 ``instances/`` 中间层，也没有共享指针文件。所有账号地位相同，
没有「启动默认账号」偏好；2.6 起升级时会清掉旧版 ``is_default`` 标记。

从系统 dash / 桌面图标启动时：

* 已有账号在运行 → 带 ``--picker`` 起同一个账号的进程，经单实例 IPC
  弹出一个独立的账号入口页；已在运行的窗口原地不动、不切页；
* 没有任何账号在运行且勾了 ``auto_login`` → 起这些账号并自动进入；
* 否则 → 起一个账号的进程，显示账户选择页。

主窗口首屏就是账户选择页（与主页、设置页同一个页面栈），不再有独立的
登录页进程；账号存在即可进入。已登录后再点图标时弹出的账号入口页是
**同进程的第二个顶层窗口**，由 IPC 的 ``picker`` 消息触发，原窗口不切页。
勾了 ``auto_login`` 的账号例外：下次启动
（含开机自启）直接进它自己的主页，不再要求用户再选一次账户；多个账号
都勾了就各自开一个独立窗口。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

APP_NAME = "MSRewardsAssistant"
DEFAULT_INSTANCE = "default"
INSTANCE_META = "instance.json"
# 2.6 起不再有「设为默认」偏好；仅用于升级时清掉存量标记，不参与任何决策
_LEGACY_DEFAULT_FLAG = "is_default"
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
# 与 config.WEEK_LOG_RE 同形；启动器保持纯标准库，不导入数据层。
_WEEK_LOG_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2}\.log$")


def _is_legacy_default_item(p: Path) -> bool:
    """是否旧版「根目录即 default 数据目录」留下的条目。"""
    if p.name in _LEGACY_DEFAULT_FILES or p.name in _LEGACY_DEFAULT_DIRS:
        return True
    if _WEEK_LOG_RE.match(p.name):
        return True                      # 按周分片的运行日志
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


def _write_meta(home: Path, ident: str, label: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": ident,
        "label": label,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    (home / INSTANCE_META).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_meta(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _drop_legacy_default_flags(root: Path) -> int:
    """清掉存量账号 ``instance.json`` 里的旧「设为默认」标记。

    2.6 起所有账号地位相同，不再读写 ``is_default``。启动器是纯标准库模块，
    在这里顺手清理一次，旧标记不会随升级留在盘上；返回清理过的账号数。
    """
    cleaned = 0
    try:
        dirs = list(root.iterdir())
    except OSError:
        return 0
    for d in dirs:
        meta_path = d / INSTANCE_META
        if not d.is_dir() or not meta_path.is_file():
            continue
        obj = _read_meta(meta_path)
        if _LEGACY_DEFAULT_FLAG not in obj:
            continue
        obj.pop(_LEGACY_DEFAULT_FLAG, None)
        try:
            meta_path.write_text(
                json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
            cleaned += 1
        except OSError:
            pass
    return cleaned


def migrate_layout() -> str:
    """旧布局 → 根目录直接是账号目录；返回 already / migrated / none。

    需要同时兼容两代旧布局：

    * 更早版本：根目录**就是** default 的数据目录（`rewards.db` / `debug.log`
      / `browser_profile/` …），其它账号在 `instances/<id>/`；
    * 中间版本：`instances/<id>/`（含 default）+ 根目录 `default_instance.json`。

    搬迁全部是同分区 rename，凭证、积分历史、日志、profile 原样保留；
    旧版默认账号指针与 `instance.json` 里的 `is_default` 标记一律丢弃。
    """
    root = root_path()
    if not root.is_dir():
        return "none"                          # 全新安装：零副作用
    cleaned = _drop_legacy_default_flags(root)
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
        if cleaned:
            return "migrated"
        return ("already" if (default_home / INSTANCE_META).is_file()
                else "none")

    moved = cleaned

    # ① 先把 instances/<id>/ 整体上移一层。**必须早于** default_home.mkdir()：
    # 旧布局里 instances/default/ 也要上移，若提前建好 root/default，
    # 「目标已存在」会把它整个跳过，首个账号的积分库就丢了。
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

    # ③ 补 meta + 丢弃旧版默认账号指针（不再转成任何标记）
    meta_path = default_home / INSTANCE_META
    meta = _read_meta(meta_path)
    if not meta.get("id"):
        meta = {"id": DEFAULT_INSTANCE, "label": "账号 1",
                "created": datetime.now().isoformat(timespec="seconds")}
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        moved += 1
    if has_pointer:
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
    _write_meta(home, DEFAULT_INSTANCE, "账号 1")
    return DEFAULT_INSTANCE


def read_accounts() -> list[dict]:
    """扫描根目录下的账号目录；所有账号地位相同，按创建顺序/id 排。"""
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
            "auto_login": bool(obj.get("auto_login", False)),
            "created": str(obj.get("created") or ""),
            "home": d,
        })
    # 首个账号（id 为 default）排在最前，其余按创建时间；仅用于展示顺序，
    # 不代表任何特权，也不影响「已有账号在运行 → 唤醒那个账号」的决策。
    out.sort(key=lambda a: (0 if a["id"] == DEFAULT_INSTANCE else 1,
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

    所有账号地位相同：按最近启动时间返回，而不是固定挑某个账号；否则再点
    应用图标永远只会唤醒同一个账号，用户刚进入的其它账号反而被晾在一边。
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
    * 已有账号在运行 → 起同一个账号的进程，带 ``--picker`` 让这次打开
      弹出独立的账号入口页（像 QQ 的开始菜单 / 桌面快捷方式），不碰
      已运行窗口的现场；
    * 否则若有账号勾了 ``auto_login`` → 起这些账号，并带 ``--enter`` 让它们
      自动进入自己的主页，不再把账户选择页又显示一遍；
    * 否则 → 起首个账号的进程，显示账户选择页（账号之间无默认/特权之分）。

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
            target = accounts[0]["id"] if accounts else DEFAULT_INSTANCE
        return {"mode": "launcher", "spawn": [target], "enter": False,
                "picker": True}

    auto = [a["id"] for a in accounts if a["auto_login"]]
    if auto:
        return {"mode": "launcher", "spawn": auto, "enter": True}

    # 没有自动登录账号：起首个账号显示账户选择页，让用户自己挑。
    target = accounts[0]["id"] if accounts else DEFAULT_INSTANCE
    return {"mode": "launcher", "spawn": [target], "enter": False}


def spawn(ident: str, enter: bool = False, picker: bool = False) -> bool:
    """拉起一个绑定该账号的进程。

    ``enter`` 让它跳过账户选择页直接进主页；``picker`` 让同账号已运行
    时经 IPC 弹出独立的账号入口页，不动原窗口。两者互斥，``enter`` 优先。
    """
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--instance", ident]
    else:
        cmd = [sys.executable, "-m", "rewards_assistant", "--instance", ident]
    if enter:
        cmd.append("--enter")
    elif picker:
        cmd.append("--picker")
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
