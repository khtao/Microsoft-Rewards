# -*- coding: utf-8 -*-
"""目录布局回归：按功能分一级包，禁止 ui/modern 这类二级嵌套。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "rewards_assistant"
PACKAGES = ("core", "automation", "ui", "runtime")


def test_only_four_first_level_packages_exist():
    dirs = sorted(p.name for p in PKG.iterdir()
                  if p.is_dir() and p.name != "__pycache__")
    assert dirs == sorted(PACKAGES), dirs
    for name in PACKAGES:
        assert (PKG / name / "__init__.py").is_file()


def test_no_second_level_package_directories():
    """每个包内只有 .py 模块，不允许再套一层目录。"""
    for name in PACKAGES:
        subdirs = [p for p in (PKG / name).iterdir()
                   if p.is_dir() and p.name != "__pycache__"]
        assert subdirs == [], (name, subdirs)
    assert not (PKG / "ui" / "modern").exists()


def test_root_holds_only_entrypoints():
    root_py = sorted(p.name for p in PKG.glob("*.py"))
    assert root_py == ["__init__.py", "__main__.py"], root_py


def test_modules_are_where_their_function_belongs():
    expected = {
        "core": ("config.py", "storage.py", "sync.py", "instances.py",
                 "debug_log.py", "state.py"),
        "automation": ("human.py", "activity_click.py", "activity_worker.py",
                       "api.py", "browser.py", "timing.py"),
        "ui": ("main_window.py", "widgets.py", "viewmodel.py",
               "account_page.py", "theme.py", "legacy.py"),
        "runtime": ("app.py", "bootstrap.py"),
    }
    for pkg, names in expected.items():
        for name in names:
            assert (PKG / pkg / name).is_file(), (pkg, name)


def test_no_relative_imports_remain_in_production_code():
    """跨包引用一律写完整路径，移动模块不再牵连相对层级。"""
    offenders = []
    for p in PKG.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        for i, line in enumerate(p.read_text("utf-8").splitlines(), 1):
            if re.match(r"\s*from \.{1,3}", line):
                offenders.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    assert offenders == [], offenders


def test_entrypoint_and_spec_point_at_new_layout():
    main = (PKG / "__main__.py").read_text("utf-8")
    assert "from rewards_assistant.runtime import bootstrap" in main
    assert "from rewards_assistant.runtime.app import main as app_main" in main
    assert "ui/modern" not in main
    spec = (ROOT / "MSRewardsAssistant.spec").read_text("utf-8")
    assert "rewards_assistant.ui.modern" not in spec
    assert "rewards_assistant.ui.main_window" in spec
    assert "rewards_assistant.runtime.bootstrap" in spec
