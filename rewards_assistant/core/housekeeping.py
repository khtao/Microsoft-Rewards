# -*- coding: utf-8 -*-
"""长期运行的资源回收：按周删过期日志，只留有限份数的导出包与快照。

应用可能连着开几周不关：每次同步、每轮自动任务都会写日志（按周分片，
超过一年由 debug_log.prune_log_files 按整周删除），每次「导出日志 / 抓取网页」
都会在数据目录里留一个带时间戳的 zip，Edge 异常退出还会留下临时 profile
目录。这里给每类产物定一个上限，按修改时间保留最新的几份，启动时和每天
各跑一次，磁盘占用不再随运行天数线性增长。

只清理**本应用自己生成的、可再生的**文件；积分库、凭证、设置、账户目录
一律不碰。
"""
from __future__ import annotations

import shutil
from pathlib import Path

from rewards_assistant.core import config, debug_log

MAX_EXPORT_ZIPS = 5                       # run-log-*.zip / rewards-pages-*.zip
MAX_EXPORT_BYTES = 64 * 1024 * 1024      # 导出包合计上限
MAX_PROFILE_DIRS = 3                      # 与 browser.prune_automation_profiles 一致

# 实际导出名用下划线（run-log_YYYYMMDD_HHMMSS.zip），旧版连字符前缀一并兼容。
EXPORT_PREFIXES = ("run-log_", "rewards-pages_", "run-log-", "rewards-pages-")
PROFILE_PREFIXES = ("automation_edge_profile_", "claim_edge_profile_")


def _prune_files(directory: Path, patterns: tuple[str, ...],
                 keep: int, total_cap: int | None = None) -> int:
    """按 mtime 倒序保留最新的 keep 个文件；再按总字节数兜底。"""
    try:
        cands = [p for pat in patterns for p in directory.glob(pat)
                 if p.is_file()]
    except OSError:
        return 0
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    kept: list[Path] = []
    total = 0
    for p in cands:
        size = p.stat().st_size
        if (len(kept) < keep
                and (total_cap is None or total + size <= total_cap)):
            kept.append(p)
            total += size
            continue
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _prune_dirs(directory: Path, prefixes: tuple[str, ...],
                keep: int) -> int:
    """删掉旧的临时 profile；正在被进程占用的删不掉就留到下次。"""
    try:
        cands = sorted(
            (d for d in directory.iterdir()
             if d.is_dir() and any(d.name.startswith(p) for p in prefixes)),
            key=lambda d: d.stat().st_mtime, reverse=True)
    except OSError:
        return 0
    removed = 0
    for d in cands[keep:]:
        before = d.exists()
        shutil.rmtree(d, ignore_errors=True)
        if before and not d.exists():
            removed += 1
    return removed


def prune_generated_files() -> dict:
    """清掉超出上限的历史产物；返回各类删除数量，失败也不抛异常。"""
    root = config.data_dir()
    export_patterns = tuple(f"{p}*.zip" for p in EXPORT_PREFIXES)
    return {
        "logs": debug_log.prune_log_files(),
        "exports": _prune_files(root, export_patterns, MAX_EXPORT_ZIPS,
                                MAX_EXPORT_BYTES),
        "profiles": _prune_dirs(root, PROFILE_PREFIXES, MAX_PROFILE_DIRS),
    }


def daily_housekeeping() -> dict:
    """供控制器每天调用一次：磁盘清理 + 内存回收在这里统一收口。"""
    return prune_generated_files()
