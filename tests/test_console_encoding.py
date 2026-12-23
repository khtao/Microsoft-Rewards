# -*- coding: utf-8 -*-
"""冻结 Windows 窗口程序的控制台编码回归。

PyInstaller ``console=False`` 仍提供 stdout/stderr，编码取自系统区域码
（英文/西欧机器上是 cp1252）。启动早期 ``_setup_fonts`` 会打印
「打包模式：内置字体 …」这类中文日志，``print`` 走 cp1252 严格编码即抛
``UnicodeEncodeError``，弹出 "Unhandled exception in script" 并终止进程。

这里复现报错时的精确前缀：``[HH:MM:SS] `` 共 11 个字符，所以异常里的
"characters in position 11-19" 正是「打包模式：内置字体」这 9 个汉字。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 与崩溃现场一致：纯中文启动日志，9 个不可编码字符紧跟 11 字符时间戳前缀
FROZEN_LOG = "打包模式：内置字体 3 个，界面 系统默认"


def _env() -> dict:
    return dict(os.environ, PYTHONIOENCODING="cp1252",
                QT_QPA_PLATFORM="offscreen")


def _run(code: str):
    return subprocess.run([sys.executable, "-c", code], cwd=str(ROOT),
                          capture_output=True, env=_env(), timeout=90)


# ---------------------------------------------------------------- 入口防护

def test_entry_point_installs_console_guard_before_any_output():
    """导入入口即把 stdout/stderr 改成 backslashreplace，中文 print 不再崩。"""
    proc = _run(
        "import sys, rewards_assistant.__main__; "
        "print('errors:', sys.stdout.errors); "
        f"print({FROZEN_LOG!r}); "
        "print('SURVIVED')")
    assert proc.returncode == 0, proc.stderr.decode("ascii", "backslashreplace")
    assert b"errors: backslashreplace" in proc.stdout
    assert b"SURVIVED" in proc.stdout
    assert b"UnicodeEncodeError" not in proc.stderr
    assert all(b < 128 for b in proc.stdout), "cp1252 下输出应保持 ASCII 安全"


def test_guard_also_wraps_streams_without_reconfigure(monkeypatch):
    """冻结运行时若无 reconfigure，包装 writer 仍让中文 print 安全。"""
    import io

    from rewards_assistant import __main__ as entry

    class BareStream(io.StringIO):
        encoding = "cp1252"

        def reconfigure(self, **_kw):
            raise AttributeError("not supported")

        def write(self, text):
            text.encode("cp1252")          # 与真实冻结流一样严格编码
            return super().write(text)

    bare = BareStream()
    monkeypatch.setattr(sys, "stdout", bare)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    entry._make_console_safe()
    print(FROZEN_LOG)
    assert isinstance(sys.stdout, type(sys.stdout))       # 已被安全包装
    assert getattr(sys.stdout, "_inner", None) is bare
    assert FROZEN_LOG not in bare.getvalue()              # 中文转义成 ASCII
    assert "\\u" in bare.getvalue()


def test_frozen_entry_script_is_the_guarded_module():
    src = (ROOT / "MSRewardsAssistant.spec").read_text("utf-8")
    assert "console=False" in src, "窗口程序没有控制台，编码来自 locale"
    assert "rewards_assistant/__main__.py" in src
    main = (ROOT / "rewards_assistant" / "__main__.py").read_text("utf-8")
    assert "def _make_console_safe()" in main
    assert "backslashreplace" in main
    # 模块级调用必须出现在 main() 定义之前：启动器之外的所有路径都先经过它
    assert main.index("_make_console_safe()\n\nif not __package__") < \
        main.index("def main(")


# ---------------------------------------------------------------- 日志兜底

def test_log_never_crashes_under_cp1252_even_without_entry_guard():
    """直接 import app（绕过入口）时 _log 自身兜底也应保住启动。"""
    proc = _run(
        "from rewards_assistant.runtime.app import Application; "
        f"Application._log(None, {FROZEN_LOG!r}); "
        "print('SURVIVED')")
    assert proc.returncode == 0, proc.stderr.decode("ascii", "backslashreplace")
    assert b"SURVIVED" in proc.stdout
    assert b"UnicodeEncodeError" not in proc.stderr


def test_setup_fonts_log_line_matches_the_crash_signature():
    """锁住崩溃现场：时间戳前缀 11 字符 + 9 个中文字符。"""
    line = f"[12:34:56] {FROZEN_LOG}"
    assert len("[12:34:56] ") == 11
    assert line[11:20] == "打包模式：内置字体"
    try:
        line.encode("cp1252")
    except UnicodeEncodeError as exc:
        assert exc.start == 11 and exc.end == 20
    else:
        raise AssertionError("cp1252 应无法编码这段中文")


def test_frozen_setup_fonts_path_survives_cp1252():
    """精确复现栈：_setup_fonts → _log → cp1252.encode，入口防护后不中断。"""
    code = """
import sys, rewards_assistant.__main__
import rewards_assistant.runtime.app as m
from rewards_assistant.runtime.app import Application
m.bootstrap = lambda: {'frozen': True, 'bundle_fonts': 3, 'qt_family': None}
m.pick_qt_font_family = lambda: None
class Host:
    _log = Application._log      # 用真实日志实现，不加任何防护
    def setFont(self, font):
        pass
host = Host()
Application._setup_fonts(host, host)
print('SURVIVED')
"""
    proc = _run(code)
    assert proc.returncode == 0, proc.stderr.decode("ascii", "backslashreplace")
    assert b"SURVIVED" in proc.stdout
    assert b"UnicodeEncodeError" not in proc.stderr


def test_debug_log_file_stays_utf8_so_chinese_is_not_lost():
    """控制台退化为转义序列，但真正的运行日志仍按 UTF-8 完整落盘。"""
    from rewards_assistant.core import debug_log

    proc = _run(
        "import rewards_assistant.core.debug_log as d; "
        f"d.info('startup', {FROZEN_LOG!r}); "
        "print('SURVIVED')")
    assert proc.returncode == 0, proc.stderr.decode("ascii", "backslashreplace")
    assert b"SURVIVED" in proc.stdout
    assert 'encode("utf-8")' in \
        (ROOT / "rewards_assistant" / "core" / "debug_log.py").read_text("utf-8")
    from rewards_assistant.core import config
    assert config.WEEK_LOG_RE.match(config.week_log_name()), \
        "运行日志按周命名（周一起止日期）"
    assert debug_log.debug_log_path().name == config.week_log_name()
    assert "def run_log_view" not in (ROOT / "rewards_assistant" / "core" /
                                      "debug_log.py").read_text("utf-8")
