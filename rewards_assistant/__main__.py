"""唯一桌面应用入口：python -m rewards_assistant。

本版本只有一种界面 —— ``--widgets`` 所指向的单列复刻界面。
``python -m rewards_assistant`` 与 ``python -m rewards_assistant --widgets``
完全等价：都走 ``app.Application`` 控制器 + ``ui.modern.ModernMainWindow``。
``--classic`` 不再启动独立窗口，只作为兼容别名映射到同一模式；
托盘「自动完成未完成任务」与主页主按钮调用同一份 ``run_pending_tasks()``。

**账号与启动器**：数据根目录下**直接**是若干账号目录（``<id>/``），没有
``instances/`` 中间层。不带 ``--instance`` 时先进入 ``bootstrap`` 启动器：
若已有账号在运行，它只拉起一个不绑定账号的 ``--picker`` 进程显示登录页；
若没有账号在运行，则给所有勾了「自动登录」的账号各拉起一个独立进程（多个
主界面同时打开），一个都没勾才显示登录页。启动器不导入数据层、不构造窗口，
随后退出。

带 ``--instance <id>`` 的进程才固定实例 id（必须在导入数据层之前），
``--auto-login`` 表示账号已存在、直接进主界面（**不做同步门**）；
``--show-login`` 由启动器显式传入，表示先显示账号选择页。每个账号有
独立的设置、积分库、加密凭证、浏览器 profile 与日志。
亦作为打包入口，从任何工作目录都能找到包。
"""
from __future__ import annotations

import os
import sys

if not __package__:
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 启动门：auto = 跳过登录页（自动登录账号）；login = 显示 QQ 风格登录页
GATE_ENV = "MS_REWARDS_LOGIN_GATE"


def main(argv=None) -> int:
    argv = list(argv if argv is not None else sys.argv)

    # 默认 auto：用户手动带 --instance 指定账号时，账号存在就直接进主界面。
    # 只有启动器显式 --show-login / --picker 才会显示账号选择页。
    rest, instance, gate, picker = [], None, "auto", False
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--instance" and i + 1 < len(argv):
            instance = argv[i + 1]
            i += 2
            continue
        if arg.startswith("--instance="):
            instance = arg.split("=", 1)[1]
            i += 1
            continue
        if arg == "--auto-login":
            gate = "auto"
            i += 1
            continue
        if arg == "--show-login":
            gate = "login"
            i += 1
            continue
        if arg == "--picker":
            picker = True
            i += 1
            continue
        rest.append(arg)
        i += 1

    # Qt 不需要看到这两个参数，避免把账号 id / 内部标志当成 Qt 选项。
    argv = [a for a in rest if a not in ("--widgets", "--classic")]

    if picker:
        # 已有账号在运行：只显示账号选择页，不绑定任何账号、不注册 IPC、
        # 不建主窗口。选中后由选择页自己拉起 / 唤醒对应账号进程。
        from rewards_assistant.ui.login_page import run_picker
        return run_picker()

    if instance is None:
        # --quit 是给已运行实例用的内部参数；启动器遇到它时绝不能反过来
        # 把一整套账号主界面又拉起来。带 --instance 时仍由 app.main() 按
        # 单实例 IPC 处理。
        if "--quit" in argv:
            return 0
        # 启动器：只做扫描与 fork，自己不绑定账号、不进入窗口。
        from rewards_assistant import bootstrap
        outcome = bootstrap.plan(None)
        for ident, spawn_gate in outcome.get("spawn", []):
            bootstrap.spawn(ident, spawn_gate)
        return 0

    # 迁移必须早于任何 instance_home()：后者会先 mkdir 当前账号目录，
    # 若先建目录再迁移，旧布局扫描会把这个刚建的空目录当成散落数据搬走。
    # bootstrap 是纯标准库模块，导入它不触碰数据层路径。
    from rewards_assistant import bootstrap
    bootstrap.migrate_layout()

    # 无论是否显式传 --instance，都在导入数据层之前把账号 id 固定进环境
    # 变量：进程运行期间在设置页把别的账号设为默认，只会影响下一次启动，
    # 不会让当前进程的数据目录 / 凭证 / IPC key 突然漂移。
    from rewards_assistant.config import instance_home, set_instance_id
    set_instance_id(instance)
    os.environ[GATE_ENV] = gate

    # 所有账号一律独立缓存：多账号同时冷启动不会争抢同一个 fontconfig。
    if sys.platform.startswith("linux"):
        cache = instance_home() / "cache"
        try:
            cache.mkdir(parents=True, exist_ok=True)
            os.environ["XDG_CACHE_HOME"] = str(cache)
        except OSError:
            pass

    # 统一状态库：启动先做完整性检查（损坏则删除重建、回默认设置），再把
    # 旧版散落的 settings/credentials/last_sync/两份日志/两个 ~/.cache 收进来。
    # 必须在导入 app 之前完成，因为 Application 构造时就会 Settings() / Store()。
    from rewards_assistant import instances, state
    instances.ensure_current_meta()
    state.ensure()
    state.migrate_legacy()

    from rewards_assistant.app import main as app_main

    return app_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
