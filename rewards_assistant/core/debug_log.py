# -*- coding: utf-8 -*-
"""唯一运行日志：按本年第几周分片，一周一份，文件名即该周起止日期。

磁盘上没有任何重复的日志文件，同一条信息也只写一次：

* 界面 / 控制器流水是 INFO，浏览器启动 / Cookie 注入 / 搜索轮次是 DEBUG，
  ``warn`` / ``error`` 额外带异常类型、完整堆栈与键值上下文；
* 拟人搜索的结构化事件以 ``ACTION `` 前缀行写进**同一份**周日志，由
  :func:`write_action` 落盘；不再由行为日志自己开一个文件句柄，也不再由
  界面把同一事件重述成第二条 INFO；
* 不再按字节轮转出 ``debug.log.1`` 之类的备份，也不在导出时生成
  ``run.log`` / ``search_actions.jsonl`` 派生视图——那些都是同一信息的副本。

跨周自然切换到新文件，单份日志不会无限增长；超过
``config.LOG_RETENTION_DAYS``（一年）的周文件由 :func:`prune_log_files`
按整周删除。所有内容都经 ``session.redact()`` 脱敏后再落盘。

开关：设置项 ``debug_log_enabled``（默认 True），或环境变量
``MS_REWARDS_DEBUG=0`` 临时关闭 DEBUG 细目；ERROR 详细记录始终写入。
"""
from __future__ import annotations

import json
import os
import re
import traceback
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from rewards_assistant.core.config import (
    LOG_RETENTION_DAYS, WEEK_LOG_RE, data_dir, week_log_name,
)

# 只读日志尾部，绝不把整份文件加载进内存。
MAX_LOG_READ_BYTES = 2 * 1024 * 1024
_ENABLED: Optional[bool] = None
_redact_fn = None                 # session.redact 延迟解析后缓存，避免每条日志查 import
_dir_ready: set[str] = set()      # 已确认存在的日志目录

LEVELS = ("DEBUG", "INFO", "WARN", "ERROR")


@lru_cache(maxsize=16)
def _path_for(directory: str, name: str) -> Path:
    return Path(directory) / name


def debug_log_path() -> Path:
    """当前周的唯一日志；多开时每个实例一份（按数据目录缓存 Path）。"""
    return _path_for(str(data_dir()), week_log_name())


def debug_enabled() -> bool:
    """DEBUG 细目开关（设置项 + 环境变量覆盖，进程内缓存一次）。"""
    global _ENABLED
    env = os.environ.get("MS_REWARDS_DEBUG", "").strip().lower()
    if env in ("0", "false", "off", "no"):
        return False
    if env in ("1", "true", "on", "yes"):
        return True
    if _ENABLED is None:
        try:
            from rewards_assistant.core.config import Settings
            _ENABLED = bool(Settings().get("debug_log_enabled", True))
        except Exception:
            _ENABLED = True
    return bool(_ENABLED)


def _redact(text: Any) -> str:
    """凭证 / 邮箱（session.redact）+ 本机绝对路径，绝不写进日志。

    ``session.redact`` 只处理 Cookie / Bearer / token / 邮箱；Playwright 的
    异常堆栈里经常带 ``C:\\Users\\...`` 或 ``/home/...`` 形式的 user-data-dir，
    这里按 ``browser_error_hint`` 的同一套规则再抹一层。
    """
    global _redact_fn
    if _redact_fn is None:
        try:
            from rewards_assistant.core.session import redact
            _redact_fn = redact
        except Exception:
            _redact_fn = str            # 导入失败也要能写日志，不抛
    try:
        t = _redact_fn(str(text))
    except Exception:
        t = str(text)
    t = re.sub(r"[A-Za-z]:[\\/][^\s'\"]+", "[本机路径已省略]", t)
    t = re.sub(r"/(?:home|Users|tmp|var)/[^\s'\"]+", "[本机路径已省略]", t)
    return t


def _exception_lines(exc: BaseException) -> list[str]:
    """异常类型 + 完整堆栈 + cause 链，**逐行**脱敏后写进周日志。"""
    lines = [f"exception={type(exc).__name__}: {_redact(exc)}"]
    try:
        tb = "".join(traceback.format_exception(
            type(exc), exc, exc.__traceback__))
        lines += [_redact(ln) for ln in tb.strip().splitlines()]
    except Exception as err:
        lines.append(f"traceback unavailable: {type(err).__name__}")
    seen = {id(exc)}
    cur = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        lines.append(f"caused by {type(cur).__name__}: {_redact(cur)}")
        try:
            lines += [_redact(ln) for ln in "".join(traceback.format_exception(
                type(cur), cur, cur.__traceback__)).strip().splitlines()]
        except Exception:
            pass
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
    return lines


def format_record(level: str, source: str, message: str, *,
                  exc: Optional[BaseException] = None,
                  fields: Optional[dict] = None, **extra: Any) -> str:
    """格式化一条记录；``fields=`` 字典与 ``**extra`` 都会写成 key=value。"""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    line = f"[{ts}] [{level}] [{_redact(source)}] {_redact(message)}"
    merged = dict(fields or {})
    merged.update(extra)
    for key, value in sorted(merged.items()):
        line += f" | {_redact(key)}={_redact(value)}"
    if exc is not None:
        for extra_line in _exception_lines(exc):
            line += "\n    " + extra_line
    return line


def _append(path: Path, lines: list[str]) -> None:
    try:
        key = str(path.parent)
        if key not in _dir_ready:
            path.parent.mkdir(parents=True, exist_ok=True)
            _dir_ready.add(key)
        text = lines[0] if len(lines) == 1 else "\n".join(lines)
        with path.open("ab") as f:
            f.write((text + "\n").encode("utf-8"))
    except OSError:
        _dir_ready.discard(str(path.parent))   # 目录可能被删，下次重试
        pass                                   # 日志失败绝不影响业务


def prune_log_files() -> int:
    """按周删除超过一年的日志；顺带清掉旧版字节轮转备份。

    每周一个文件即一个删除单元，绝不做「按行裁剪」造成同一信息散在两份里。
    返回删除个数，失败静默跳过，不影响业务。
    """
    root = data_dir()
    cutoff = datetime.now().date() - timedelta(days=LOG_RETENTION_DAYS)
    current = str(debug_log_path())
    removed = 0
    try:
        files = list(root.glob("*.log")) + list(root.glob("debug.log.*"))
    except OSError:
        return 0
    seen: set[str] = set()
    for p in files:
        key = str(p)
        if key in seen or key == current:
            continue
        seen.add(key)
        m = WEEK_LOG_RE.match(p.name)
        if m:
            try:
                end = date.fromisoformat(m.group(2))
            except ValueError:
                continue
            if end >= cutoff:
                continue
        elif not p.name.startswith("debug.log."):
            continue
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def read_recent_text(max_bytes: int = MAX_LOG_READ_BYTES) -> str:
    """只读当前周日志尾部，避免长期运行后把整份文件加载进内存。"""
    path = debug_log_path()
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                data = f.read()
                # 丢掉首尾不完整的行，保证视图按整行解析
                lines = data.splitlines(keepends=True)[1:]
                data = b"".join(lines)
            else:
                data = f.read()
        return data.decode("utf-8", errors="replace")
    except OSError:
        return ""


def write_action(rec: dict) -> None:
    """拟人搜索的一条结构化事件：只写一次，落在当前周日志里。

    旧实现由 ActionLogger 自己持有文件句柄写 ``ACTION `` 行，界面又把同一
    事件重述成一条 INFO；这里统一成一个入口，两者都不再重复落盘。
    """
    try:
        line = "ACTION " + _redact(json.dumps(rec, ensure_ascii=False))
    except (TypeError, ValueError):
        return
    _append(debug_log_path(), [line])


def write(level: str, source: str, message: str, *,
          exc: Optional[BaseException] = None, **fields: Any) -> None:
    """写一条记录进当前周的唯一日志；一条只落一次。"""
    level = level.upper()
    if level not in LEVELS:
        level = "DEBUG"
    if level == "DEBUG" and not debug_enabled():
        return
    record = format_record(level, source, message, exc=exc, fields=fields)
    _append(debug_log_path(), [record])


def debug(source: str, message: str, **fields: Any) -> None:
    write("DEBUG", source, message, **fields)


def info(source: str, message: str, **fields: Any) -> None:
    write("INFO", source, message, **fields)


def warn(source: str, message: str, *,
         exc: Optional[BaseException] = None, **fields: Any) -> None:
    write("WARN", source, message, exc=exc, **fields)


def error(source: str, message: str, *,
          exc: Optional[BaseException] = None, **fields: Any) -> None:
    """错误：周日志里记完整堆栈，不再另写一份摘要或派生日志。"""
    write("ERROR", source, message, exc=exc, **fields)
