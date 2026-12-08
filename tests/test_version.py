# -*- coding: utf-8 -*-
"""版本号单一真源 + GitHub 首页要素（动图 / Actions 徽章 / 带版本架构的 Release）。

``config.APP_VERSION`` 是真源；`.deb` / macOS Info.plist / CI 都动态读它，
只有 Inno Setup 与其校验脚本各存一份字面量，必须锁住不漂移。
"""
from __future__ import annotations

import re
from pathlib import Path

from rewards_assistant.core.config import APP_VERSION

ROOT = Path(__file__).resolve().parents[1]
VERSION = "2.4"
STALE = re.compile(r"(?<![0-9A-Za-z_.])2\.[0123](?![0-9A-Za-z_.])")


def _read(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


def test_app_version_is_the_single_source():
    assert APP_VERSION == VERSION
    assert _read("README.md").startswith(f"# 积分活动管理助手 {VERSION}")
    assert '#define MyAppVersion "2.4"' in _read("installer/setup.iss")
    assert "$VersionExpected = '2.4'" in _read("installer/verify_setup.ps1")


def test_readme_is_github_ready():
    text = _read("README.md")
    # 状态随 GitHub Actions 变化，版本随 Release 变化
    assert "actions/workflows/build.yml/badge.svg" in text
    assert "github/v/release/" in text
    # 唯一演示图：正常窗口大小的滚动 GIF，浅色 / 深色合一
    assert "![界面演示](assets/overview.gif)" in text
    assert (ROOT / "assets" / "overview.gif").is_file()
    assert "docs/" not in text and "ARCHITECTURE.md" not in text
    for token in ("--instance", "多开", "MS_REWARDS_INSTANCE",
                  "长期运行", "X-Processor-Requirement"):
        assert token in text, token


def test_readme_and_packaging_carry_version_and_arch():
    readme = _read("README.md")
    for token in ("MSRewardsAssistant_2.4_x64_Setup.exe",
                  "ms-rewards-assistant_2.4_amd64.deb",
                  "MSRewardsAssistant_2.4_arm64.dmg"):
        assert token in readme, token
    assert not STALE.search(readme), "README 里残留了旧版本号"
    assert "_${VERSION}_${ARCH}.deb" in _read("build_deb.sh")
    assert "_${VERSION}_${ARCH}.dmg" in _read("build_macos.sh")
    bat = _read("installer/build_inno.bat")
    assert "_%VER%_%ARCH%_Setup" in bat
    assert "/dMyOutputBaseFilename" in bat and "/dMyArchAllowed" in bat
