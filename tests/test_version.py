# -*- coding: utf-8 -*-
"""版本号单一真源：只校验源码常量与打包配置，不涉及 README / 文档内容。

``config.APP_VERSION`` 是真源；`.deb` / macOS Info.plist / CI 都动态读它，
只有 Inno Setup 与其校验脚本各存一份字面量，必须锁住不漂移。
"""
from __future__ import annotations

from pathlib import Path

from rewards_assistant.core.config import APP_VERSION

ROOT = Path(__file__).resolve().parents[1]
VERSION = "2.6.7"


def _read(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


def test_app_version_is_the_single_source():
    assert APP_VERSION == VERSION
    assert f"APP_VERSION = '{VERSION}'" in _read("MSRewardsAssistant.spec")
    assert f'#define MyAppVersion "{VERSION}"' in _read("installer/setup.iss")
    assert f"$VersionExpected = '{VERSION}'" in _read("installer/verify_setup.ps1")


def test_packaging_reads_version_dynamically():
    deb = _read("build_deb.sh")
    mac = _read("build_macos.sh")
    yml = _read(".github/workflows/build.yml")
    assert "APP_VERSION" in deb and "${VERSION}" in deb
    assert "${VERSION}" in mac and "CFBundleShortVersionString" in yml
    assert "config import APP_VERSION" in yml
