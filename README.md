# 积分活动管理助手 2.4

| 主页 | 设置页 | 深色主题 |
| --- | --- | --- |
| ![主页](docs/previews/home.png) | ![设置页](docs/previews/settings_full.png) | ![深色主题](docs/previews/dark.png) |

每天打开一次，今天的积分就都在眼前了。

**积分活动管理助手** 是一个独立开发、非官方的桌面小工具，用 Python + Qt 把 Microsoft Rewards 的积分、每日任务与积分日历收进一个干净的窗口：三项积分取页面显示值，圆环显示今日进度，积分日历只画真正有分的日子。读不到就老实显示 `--`，绝不写一个看起来很确定的 0。

它克制得有点固执：

- **只读**：登录之后同步只发两个 GET，不代填密码、不导出 Cookie、不自动领取积分。首次登录由你本人在弹出的 Edge 窗口完成（含 MFA），凭证加密后只留在本机。
- **本地**：积分记录、设置、凭证与同步状态合并进一个 `rewards.db`，运行日志只有一份 `debug.log`（含完整错误堆栈；导出的 `run.log` 只是按级别过滤出来的视图）。每个账号按名称独占一份目录，多开也不会串号；状态库损坏会自动重建并回落到默认设置，写不进盘时也有独立文件兜底。导出的日志包与网页快照包文件名都带日期时间。
- **顺手**：浅色 / 深色 / 跟随系统、中文 / English、动画常开、不用鼠标悬浮提示；定时运行最多 10 个时间点，托盘里就能一键同步。
- **该手动的手动**：领取积分请到官网自己点。项目里那个实验性的自动完成任务链路只作辅助；Microsoft Rewards 要求奖励搜索由用户本人手动进行，**不要依赖它获取积分**。

Microsoft、Bing、Microsoft Edge 与 Microsoft Rewards 仅用于说明兼容环境，相关商标归其权利人所有。更细的架构、数据流与构建说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 安装

### 直接运行

环境：**Python 3.10+**、带图形桌面的 Windows / macOS / Linux，并已安装 [Microsoft Edge](https://www.microsoft.com/edge)。

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m rewards_assistant
```

运行时只有三个依赖：`PySide6-Essentials`、`requests`、`playwright`。首次启动后点右上角设置 → **打开浏览器登录**，登录窗口里的循环动图会把五步流程演一遍；在弹出的 Edge 窗口里登录并完成 MFA，再点「我已完成登录」即可开始同步。

### 安装包

不想装 Python，直接从 [Releases](https://github.com/khtao/Microsoft-Rewards/releases) 下载对应平台的产物：

| 平台 | 产物 | 安装方式 |
| --- | --- | --- |
| Windows | `MSRewardsAssistantSetup.exe` | 双击走安装向导（界面跟随系统语言：中文／英文），可选为所有用户安装，装完可直接打开 |
| Ubuntu / Debian | `ms-rewards-assistant_2.4_amd64.deb` | `sudo apt install ./ms-rewards-assistant_2.4_amd64.deb` |
| macOS | `MSRewardsAssistant_2.4_<arch>.dmg` | 打开后把 .app 拖进 Applications |

也可以自己从源码构建（建议 Python 3.12 / 3.13）：

- Ubuntu / Debian：`./build_deb.sh` → `.deb`
- Windows：`installer\build_inno.bat` → 单文件 `MSRewardsAssistantSetup.exe`
- macOS：`bash build_macos.sh` → `.app` + `.dmg`（需在 macOS 本机运行）

### 多账号（可选）

数据根目录下**按账号名称直接分目录**，没有中间层也没有指针文件：积分库、设置、凭证、浏览器配置与日志互不干扰，默认账号也完全独立、可以整体删除。

第一次启动就是账户选择页：选一个已有账号进入，或切到「创建账户」新建一个，创建完直接进入。选中的账号会直接打开自己的主页，默认账号不会额外留出窗口或托盘图标；所有账号地位相同，再点应用图标唤醒的是最近使用的那个账号。每个账号的积分、设置与登录状态各自独立，可随时在设置里切回账户页换账号；选中账号即可进入，不要求先同步一次。

想直接指定账号也可以：

```bash
python -m rewards_assistant --instance work
# 或：MS_REWARDS_INSTANCE=work python -m rewards_assistant
```

`--widgets` / `--classic` 是兼容别名，和默认命令完全一致。

### 代码结构

源码按功能分进**四个一级包**，每个包内都是平铺的模块，不再有 `ui/modern` 这类二级目录：

| 目录 | 职责 |
| --- | --- |
| `core/` | 配置、只读解析、SQLite、账户与同步状态、凭证、通知、日志 |
| `automation/` | Edge 自动化、拟人行为、活动卡片点击、搜索、领取 |
| `ui/` | 窗口、控件、主题、账户页、登录插画与经典执行内核 |
| `runtime/` | 应用控制器、托盘调度与纯标准库启动器 |

包根只留 `__init__.py` 与 `__main__.py` 两个入口文件；模块之间一律用绝对导入，移动文件不会再牵连一串相对层级。

### 自动完成任务的行为

检测到每日活动或日常任务未完成时，自动完成任务会：

1. 启动唯一一份 Edge，**先静置 8~10 秒**（随机取样、可被「停止」打断），期间完全不移动鼠标，让页面与登录态先稳定；
2. 侧栏入口与活动卡片一律走贝塞尔鼠标轨迹 + 毫秒级时间抖动，不再用直线 `mouse.move` 或 `locator.click()`；轨迹点数、每步间隔、过冲概率、点击前停顿与按下时长都由设置里的**拟人强度**（低 / 中 / 高 = 1 / 2 / 3）决定，同一档位也驱动后续搜索；
3. 卡片点击与拟人搜索复用同一个浏览器，整轮结束后才统一同步一次。

这条链路仍是实验性辅助功能，请遵守上文「该手动的手动」的说明。
