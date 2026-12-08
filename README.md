# 积分活动管理助手 2.4

[![Build packages](https://github.com/khtao/Microsoft-Rewards/actions/workflows/build.yml/badge.svg)](https://github.com/khtao/Microsoft-Rewards/actions/workflows/build.yml)
[![Latest release](https://img.shields.io/github/v/release/khtao/Microsoft-Rewards?label=release)](https://github.com/khtao/Microsoft-Rewards/releases)

一个独立开发、**非官方**的 Microsoft Rewards 桌面小工具。用 Python + Qt 把积分、每日任务与积分日历收进一个干净的窗口：三项积分取页面显示值，圆环显示今日进度，积分日历只画真正有分的日子。读不到就老实显示 `--`，绝不写一个看起来很确定的 0。

## 安装

Release 文件名统一带上**版本号**与**处理器架构**，不再有 `Setup.exe` 这种看不出版本和能否安装的文件：

| 平台 | Release 文件（2.4） | 处理器要求 | 安装 |
| --- | --- | --- | --- |
| Windows | `MSRewardsAssistant_2.4_x64_Setup.exe`（另有 `arm64` / `x86`） | x86-64-v2（SSE4.2、POPCNT）/ ARMv8-A / x86 | 双击走安装向导，界面跟随系统语言（中文／英文），可选为所有用户安装，装完可直接打开 |
| Ubuntu / Debian | `ms-rewards-assistant_2.4_amd64.deb`（或 `arm64`） | x86-64-v2 / ARMv8-A | `sudo apt install ./ms-rewards-assistant_2.4_amd64.deb` |
| macOS | `MSRewardsAssistant_2.4_arm64.dmg`（或 `x86_64`） | Apple Silicon / Intel x86-64-v2 | 打开后把 .app 拖进 Applications；ad-hoc 签名、未公证，被 Gatekeeper 拦时右键「打开」 |

处理器要求不只是写在名字里：`.deb` 的 control 有 `X-Processor-Requirement`，Windows 安装向导用 `ArchitecturesAllowed` 拒绝不匹配的机器，macOS 镜像按构建机架构产出、不做 universal2 合并。CI 在上传前会校验文件名确实含版本与架构。

## 从源码运行

```bash
pip install -r requirements.txt
python -m rewards_assistant
```

不带参数先进入启动器：已有账号在运行就唤醒它的窗口，否则启动默认账号；带 `--instance <id>` 则固定该账号并直接进入。测试用 `pip install -r requirements-dev.txt` 后 `python -m pytest -q`（Linux 无图形环境需 `QT_QPA_PLATFORM=offscreen`）。

## 构建

| 平台 | 命令 | 产物 |
| --- | --- | --- |
| Ubuntu | `bash build_ubuntu.sh` → `bash build_deb.sh` | `deb-dist/*.deb` |
| Windows | `build_windows.bat` → `installer\build_inno.bat` | `MSRewardsAssistant_<版本>_<架构>_Setup.exe` |
| macOS | `bash build_macos.sh` | `dist/*.app` + `macos-dist/*.dmg` |

三个平台共用 `MSRewardsAssistant.spec`，版本号唯一真源是 `core/config.py` 的 `APP_VERSION`。 push 会跑全套离线测试与脚本语法检查，打 `v*` 标签时由 GitHub Actions 把三平台安装包一起挂到 Release —— 上面的徽章反映的就是这条流水线的实时状态。

## 代码结构

源码按功能分四个一级包，包内平铺、跨包一律绝对导入：

| 包 | 职责 |
| --- | --- |
| `core/` | 配置、只读解析、SQLite、账户与同步状态、凭证、通知、日志、资源回收 |
| `automation/` | Edge 自动化、拟人行为、活动卡片、搜索与领取 |
| `ui/` | 唯一 Qt Widgets 界面、主题、控件、账户页与经典执行内核 |
| `runtime/` | 应用控制器、托盘调度与纯标准库启动器 |

数据流：`runtime/app.py` → `core/sync.py` → `core/session.py`（五态探测 / 只读抓取）→ `core/readonly_report.py` 纯函数解析 → `core/storage.py` → `ui/`。自动完成任务的浏览器链路由 `automation/activity_worker.py` 持有唯一的 Playwright 实例并续跑 `automation/api.py`。

## 合规与声明

Microsoft Rewards 要求奖励搜索由本人手动进行，不建议用自动链路获取积分；本项目不提供任何绕过官方规则的能力。Microsoft、Bing、Microsoft Edge 与 Microsoft Rewards 仅用于说明兼容环境，相关商标归其权利人所有。本项目与 Microsoft 无关联、非官方、不提供担保。
