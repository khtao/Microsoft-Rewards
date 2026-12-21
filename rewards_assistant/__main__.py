"""唯一桌面应用入口：``python -m rewards_assistant``。

``--widgets`` 与默认启动完全等价，都走 ``runtime/app.py`` 的
``Application`` 控制器 + ``ui/main_window.py`` 的 ``ModernMainWindow``；
``--classic`` 只是兼容别名。托盘「自动完成未完成任务」与主页主按钮
调用同一份 ``run_pending_tasks()``。

**账号与启动器**：数据根目录下**直接**是若干账号目录（``<id>/``），没有
``instances/`` 中间层。不带 ``--instance`` 时进入 ``bootstrap`` 启动器：已有
账号在运行就带 ``--picker`` 弹出独立的账号入口页、原有窗口不动；没有
运行中的账号则自动进入勾了自动登录的账号，一个都没勾才显示账户选择页。
启动器不导入数据层、不构造窗口，随后退出。

主窗口首屏是**账户选择页**（与主页、设置页同一个页面栈），账号存在即可
进入，没有独立登录页进程。勾了自动登录的账号在启动器里直接带 ``--enter``
拉起，开机自启命令也固定账号并带 ``--enter``，两者都跳过账户选择页直接
进入该账号主页。带 ``--instance <id>`` 的进程在导入数据层之前固定实例 id；
每个账号有独立的设置、积分库、加密凭证、浏览器 profile 与日志。账户选择页
替用户选好账号后，同样用 ``--enter`` 另起该账号进程。

亦作为打包入口，从任何工作目录都能找到包。
"""
from __future__ import annotations

import os
import sys


def _make_console_safe() -> None:
    """冻结的 Windows 窗口程序里 stdout/stderr 按系统区域码是 cp1252。

    ``console=False`` 时 PyInstaller 仍提供文本流，编码取自 locale；启动早期
    ``_setup_fonts`` 打印中文日志会抛 ``UnicodeEncodeError``，直接弹出
    "Unhandled exception in script" 并终止进程。只把错误策略改成
    ``backslashreplace``（不改编码本身），不可编码字符变成 ASCII 转义，
    正常 UTF-8 终端与 debug.log 的 UTF-8 落盘都不受影响。
    必须在任何中文输出、任何业务模块导入之前执行。
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="backslashreplace")
                continue
            except (OSError, ValueError, AttributeError):
                pass
        # 少数冻结运行时不提供 reconfigure：包一层安全 writer，让项目里
        # 其它模块的中文 print（automation/api、browser、geo 等）同样不会崩。
        class _SafeStream:
            def __init__(self, inner):
                self._inner = inner
                self.encoding = getattr(inner, "encoding", None) or "ascii"

            def write(self, text):
                try:
                    return self._inner.write(text)
                except UnicodeEncodeError:
                    return self._inner.write(
                        text.encode(self.encoding, "backslashreplace")
                            .decode(self.encoding))

            def flush(self):
                return self._inner.flush()

            def __getattr__(self, key):
                return getattr(self._inner, key)

        setattr(sys, name, _SafeStream(stream))


_make_console_safe()

if not __package__:
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main(argv=None) -> int:
    argv = list(argv if argv is not None else sys.argv)

    rest, instance = [], None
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
        # 旧版快捷方式可能仍带这些参数：忽略即可。现在自动登录按账号存
        # instance.json，由启动器 / 开机自启命令统一转成 --enter。
        # 注意：``--picker`` 不是旧参数，是启动器 spawn 传给 app 的内部
        # 指令（再启动类入口弹独立账号入口页），必须保留在 rest 里交给
        # app_main；丢掉它就会退化成普通的 "show" 唤起，入口页永远弹不出来。
        if arg in ("--auto-login", "--show-login"):
            i += 1
            continue
        rest.append(arg)
        i += 1

    # Qt 不需要看到内部参数，避免把账号 id 当成 Qt 选项。
    argv = [a for a in rest if a not in ("--widgets", "--classic")]

    if instance is None:
        # --quit 是给已运行实例用的内部参数；启动器遇到它时绝不能反过来
        # 把一整套账号主界面又拉起来。带 --instance 时仍由 app.main() 按
        # 单实例 IPC 处理。
        if "--quit" in argv:
            return 0
        from rewards_assistant.runtime import bootstrap
        outcome = bootstrap.plan(None)
        # 勾了自动登录的账号直接进自己的主页；已有账号在运行时，本次
        # 打开只弹一个独立的账号入口页，不切已运行窗口的页面。
        enter = bool(outcome.get("enter", False))
        picker = bool(outcome.get("picker", False))
        for ident in outcome.get("spawn", []):
            bootstrap.spawn(ident, enter=enter, picker=picker)
        return 0

    # 迁移必须早于任何 instance_home()：后者会先 mkdir 当前账号目录，
    # 若先建目录再迁移，旧布局扫描会把这个刚建的空目录当成散落数据搬走。
    # bootstrap 是纯标准库模块，导入它不触碰数据层路径。
    from rewards_assistant.runtime import bootstrap
    bootstrap.migrate_layout()

    # 无论是否显式传 --instance，都在导入数据层之前把账号 id 固定进环境
    # 变量：进程运行期间账号 id 不再变化，不会让当前进程的数据目录 /
    # 凭证 / IPC key 突然漂移。
    from rewards_assistant.core.config import instance_home, set_instance_id
    set_instance_id(instance)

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
    from rewards_assistant.core import instances, state
    instances.ensure_current_meta()
    state.ensure()
    state.migrate_legacy()

    from rewards_assistant.runtime.app import main as app_main

    return app_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
