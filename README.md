<h1 align="center">积分活动管理助手</h1>

<p align="center"><b>每天打开一次，今天的积分就都在眼前了。</b></p>

<p align="center">
  <a href="https://github.com/khtao/Microsoft-Rewards/actions/workflows/build.yml"><img src="https://github.com/khtao/Microsoft-Rewards/actions/workflows/build.yml/badge.svg" alt="Build packages"></a>
  <a href="https://github.com/khtao/Microsoft-Rewards/releases"><img src="https://img.shields.io/github/v/release/khtao/Microsoft-Rewards?label=release&amp;color=brightgreen" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/Windows%20%7C%20macOS%20%7C%20Linux-2ea44f?logo=linux&amp;logoColor=white" alt="Windows / macOS / Linux">
</p>

<p align="center"><sub>独立开发 · 非官方 · 本地优先 · 只读同步</sub></p>

<table>
  <tr>
    <td width="33%" align="center"><b>☀️ 亮色主题</b><br><img src="assets/light.gif" width="100%" alt="亮色主题演示"><br><sub>主页与设置页自动滚动</sub></td>
    <td width="33%" align="center"><b>🌙 暗色主题</b><br><img src="assets/dark.gif" width="100%" alt="暗色主题演示"><br><sub>同一套界面换一套配色</sub></td>
    <td width="33%" align="center"><b>⚙️ 运行过程</b><br><img src="assets/running.gif" width="100%" alt="运行过程演示"><br><sub>状态行与主按钮实时变化</sub></td>
  </tr>
</table>

<p align="center"><sub>三张均为 392×760 的真实窗口画面，逐帧滚动、无限循环；由 <code>tools/render_readme_gifs.py</code> 离线生成，不联网、不启动浏览器。</sub></p>

---

## ✨ 它是什么

一个**独立开发、非官方**的 Python 桌面小工具，用来在本机查看与整理 Microsoft Rewards 的活动信息、记录积分变化、设置提醒，并提供部分浏览器操作辅助功能。

它用 Python + Qt 把积分、每日任务与积分日历收进一个干净的窗口：三项积分取页面显示值，圆环显示今日进度，日历只画真正有分的日子。**读不到就老实显示 `--`，绝不写一个看起来很确定的 `0`。**

> [!NOTE]
> 它克制得有点固执：**只读**（同步只发两个 GET，不代填密码、不导出 Cookie、不自动领取）、**本地**（积分库、设置、凭证、日志全在本机，每个账号一份）、**顺手**（浅色 / 深色 / 跟随系统、中文 / English、托盘一键同步、定时提醒）。

## 📦 安装

### 环境要求

| 项目 | 要求 |
| --- | --- |
| 免安装运行 | 带图形桌面的 Windows / macOS / Linux，已安装 **Microsoft Edge** |
| 源码运行 | **Python 3.10+**，运行时依赖只有三个：`PySide6-Essentials`、`requests`、`playwright` |
| 网络 | 仅同步与首次登录时需要；积分记录与界面完全离线可用 |

### 方式一：下载安装包（推荐）

去 [Releases](https://github.com/khtao/Microsoft-Rewards/releases) 挑对应平台的产物即可，版本号与处理器架构都写在文件名里：

| 平台 | 文件名格式 | 处理器要求 | 怎么用 |
| --- | --- | --- | --- |
| Windows | `MSRewardsAssistant_<版本>_<架构>_Setup.exe` | x86-64-v2 / ARMv8-A / x86 | 双击走安装向导，界面跟随系统语言，可选「为所有用户安装」 |
| Ubuntu / Debian | `ms-rewards-assistant_<版本>_<架构>.deb` | x86-64-v2 / ARMv8-A | `sudo apt install ./<下载的文件>.deb` |
| macOS | `MSRewardsAssistant_<版本>_<架构>.dmg` | Apple Silicon / Intel x86-64-v2 | 打开后把 .app 拖进 Applications |

> [!TIP]
> 具体版本号以 Releases 页面为准，上方 Release 徽章会自动跟随。Windows 安装向导会拒绝架构不匹配的机器，`.deb` 的 control 里也写有 `X-Processor-Requirement`。macOS 镜像是 ad-hoc 签名、未公证，被 Gatekeeper 拦时右键「打开」即可。

### 方式二：从源码运行

```bash
git clone https://github.com/khtao/Microsoft-Rewards.git
cd Microsoft-Rewards
python -m pip install -r requirements.txt
python -m rewards_assistant
```

`--widgets` / `--classic` 都是兼容别名，与默认命令完全一致。想直接指定账号：

```bash
python -m rewards_assistant --instance <账号目录名>
# 或设置环境变量 MS_REWARDS_INSTANCE=<账号目录名>
```

### 方式三：自行构建

建议 Python 3.12 / 3.13，三个平台共用同一份 `MSRewardsAssistant.spec`：

| 平台 | 命令 | 产物目录 |
| --- | --- | --- |
| Ubuntu / Debian | `bash build_deb.sh` | `deb-dist/` |
| Windows | `build_windows.bat` → `installer\build_inno.bat` | 仓库根目录 |
| macOS | `bash build_macos.sh` | `dist/` + `macos-dist/` |

## 🧭 使用

### 首次启动与登录

1. 启动后进入**账户切换页**：选中某个账号点「打开」，或点账户列表下方的「+」在本页填名称和头像新建。「+」与「打开」是同一行里两个分开的按键，共用同一套蓝底白字样式、同高、等宽平分整行（各占主界面宽度的一半）、彼此独立，「打开」只有文字不带图标；新账号建好只会选中它、不会自动弹窗口，点「打开」才进入。卡片可按住拖动排序，右侧带文字说明的「管理账户」「删除账户」键就在本页内联改名换图标或删除账户，不再有单选圆点、底部工具卡和固定操作区。每张卡直接显示「运行中 / 未运行」与「已登录 / 未登录」。每个账号的数据完全独立、地位相等，选谁就打开谁。
2. 设置页「运行环境」设置项已移除；**账号设置**按键在「关于」卡片下、「导出日志」上方，与「导出日志」同款样式，点它切到账户切换页。该页是扁平化布局，打开时页面元素依次淡入；当前账号的昵称显示为绿色、昵称前有绿色呼吸圆点标识，其它账号保持原色。页顶「‹」返回键与积分日历的左侧翻页键同款，回到刚才所在的页面（从设置页进就回设置页，滚动位置和开关状态都保留）。语言完全由设置页的「语言」项统一控制，账户页本身不提供切换按键。
3. 账号卡是 3 列 × 2 行统一网格：首列跨两行放 48px 头像、圆形对钩与「自动登录」，三者水平居中、纵向等间距 3px；上排中列放昵称与积分、末列放「管理账户」胶囊键，下排中列放运行状态、末列放「删除账户」胶囊键，下排三项共用底边、中列三项共用左边界；没有分隔线，所有卡片同高同行高。自动登录按账号单独保存，设置页不再有这个开关。勾上后下次启动直接进入该账号主页，不再显示账户切换页；多个账号都勾了，就各自打开独立窗口。
4. 在主界面点顶栏的登录状态徽章，或进入设置页的登录入口，登录窗口里的循环动画会把五步流程演一遍。
5. 在弹出的 Edge 窗口里由**你本人**完成登录（含 MFA），再回来点「我已完成登录」。凭证加密后只留在本机，随后即可同步。

> [!TIP]
> **点「打开」时**（主窗口内的账户切换页）：选中的就是当前运行中的账号，直接返回进来之前的页面；选中的是另一个已在运行的账号，把那个窗口弹到前台，当前窗口保持原样；选中的是未运行的账号，才另起独立进程进入。任何情况都不会关掉当前窗口再打开选中的账号。
>
> **从系统 dash / 桌面图标 / 开始菜单打开时**：没有任何运行中的账号，就自动进入勾了「自动登录」的账号；一个都没勾才显示账户切换页。已有运行中的账号时，只**弹出一个独立的账号入口页**，原窗口的页面、滚动位置与开关状态一律不动——和 QQ 用桌面快捷方式再开一个登录页来登另一个号一样。这个入口页里若选中已登录的账号，会明确提示「该账号已登录，不能重复打开」，并给出「切换到它的窗口」的旁路；选未运行的账号才另起进程进入，选完入口页自行关闭。托盘的「显示主页面」仍只恢复已有窗口的现场，与图标入口分工。
>
> 低内存休眠期窗口虽已销毁，图标点击同样能弹出这个入口页；提示文案随设置页的语言在中英文间切换。这个独立入口页没有上级页面，因此不显示「‹」返回键，顶部只保留账号计数；窗口尺寸与主窗口默认尺寸一致（392×760，固定不可最大化）。
>
> 设置页打开「开机自动启动」后，开机命令会固定**当前这个账号**并直接进入它的主页、安静待在托盘，不需要再选一次账户；所有账号一视同仁，各写各的自启项。

> 数据根目录下按账号名称直接分目录，没有中间层也没有指针文件，更没有「设为默认」这类设定：积分库、设置、凭证、浏览器配置与日志互不干扰，每个账号都独立、可整体删除。

### 主界面能做什么

| 区域 | 作用 |
| --- | --- |
| 左上头像 + 账户名 | 当前账号身份，改名或换图标即时刷新 |
| 进度圆环 | 今日完成度；**点圆环**就是唯一的手动刷新入口 |
| 三张积分卡 | 可用积分 / 今日积分 / 可领取，取页面显示值 |
| 任务分组 | 搜索任务、每日活动、日常任务逐条列出完成状态 |
| 积分日历 | 日 / 周 / 月视图，只画真正有分的日子 |
| 状态行 | 简短中文，随同步、运行、完成状态实时切换 |
| 右上角齿轮 | 设置：主题、语言、同步间隔、提醒、拟人强度等 |
| 托盘 | 右键菜单顶部显示当前账户昵称（只读标题，改名后弹出即刷新）、一键同步、定时运行、关闭窗口最小化到托盘 |

浅色 / 深色 / 跟随系统、中文 / English 随时可切；界面里没有鼠标悬浮提示，动画恒定开启。

### 定时、提醒与自动完成

- **定时同步**与**早 / 晚提醒**各自独立，自动运行最多可设 10 个时间点；任务全部完成时可静默。
- 主按钮或托盘里的「自动完成未完成任务」会共用一个 Edge 实例依次处理活动卡片与搜索：浏览器打开后**先转到 Bing 搜索主页**，页面稳定后再静置 8~10 秒才动鼠标；活动卡片按原有顺序完整点一轮，随机延时等官方记账后，用同一份本机凭证只读取 `/dashboard` + `/earn` 核验「任务完成态 + 今日/可用积分」，**只对未完成或没见到积分的卡片补点**（最多 3 遍），避免首次打开只预热不计分、也避免重复打开已完成卡片；之后的轨迹与时间抖动随设置里的**拟人强度**（低 / 中 / 高）变化，随时可点「停止自动运行」中断。核验不写库、不弹中间态，整轮结束仍统一同步一次刷新界面。

> [!WARNING]
> 领取积分请到官网自己点。Microsoft Rewards 要求奖励搜索由用户本人手动进行，自动链路只作辅助，**不要依赖它获取积分**。

### 长期挂着不关

运行日志按 ISO 周分片（文件名即该周周一至周日），不按字节轮转、不留重复备份，超过一年的按整周删除；导出的 zip 最多 5 个、合计 64 MiB，临时浏览器目录每族最多 3 个；每天还会回收已结束的 worker、清空位图缓存并做一次内存整理。积分库、凭证、设置与账户目录一律不会被清理。

## 🧩 功能一览

| | |
| --- | --- |
| 🔒 **只读同步** | 两个 GET + 纯函数解析，不写官方接口、不导出 Cookie |
| 🗂 **统一本地库** | 积分、设置、凭证、同步状态落在同一个 `rewards.db`，运行日志按周一份、无冗余 |
| 👥 **多账号隔离** | 一账号一目录，独立设置 / 凭证 / 浏览器 profile / 日志，可同时开多个窗口 |
| 🔑 **自动登录** | 按账号勾选，启动 / 开机自启直接进对应主页，不用再选一次账户 |
| 🎨 **干净界面** | 标准齿轮、纯中文状态行、精简设置页、积分日历、亮暗双主题 |
| 🛡 **稳妥降级** | 状态库损坏自动重建并回默认设置；读不到数据就显示 `--` |
| ♻️ **有界资源** | 日志、导出包、临时目录、内存都有上限，适合常年驻留 |

## 🗂 代码结构

源码按功能分四个一级包，包内平铺、无二级目录，跨包一律绝对导入：

| 包 | 职责 |
| --- | --- |
| `core/` | 配置、只读解析、SQLite、账户与同步状态、凭证、通知、日志、资源回收 |
| `automation/` | Edge 自动化、拟人行为、活动卡片、搜索与领取 |
| `ui/` | 唯一 Qt Widgets 界面、主题、控件、账户页与经典执行内核 |
| `runtime/` | 应用控制器、托盘调度与纯标准库启动器 |

数据流：`runtime/app.py` → `core/sync.py` → `core/session.py`（会话探测 / 只读抓取）→ `core/readonly_report.py` 纯函数解析 → `core/storage.py` → `ui/`。

## 🛠 开发

```bash
python -m pip install -r requirements-dev.txt
QT_QPA_PLATFORM=offscreen python -m pytest -q     # Linux 无图形环境
```

- 测试只覆盖实质性代码行为，不依赖文档内容；Linux 需 `libegl1` / `libgl1` 等 Qt 基础运行库。
- 重新生成首页三张演示图：先 `python -m pip install pillow`，再执行 `python tools/render_readme_gifs.py`。
- push / PR 会触发 [GitHub Actions](https://github.com/khtao/Microsoft-Rewards/actions/workflows/build.yml)，跑完离线测试与脚本语法检查后分别构建三平台安装包；打 `v*` 标签时把三平台产物一起挂到 Release，顶部徽章随之变化。

## ⚖️ 合规与声明

本项目与 Microsoft 无关联、非官方、不提供任何担保，也不提供绕过官方规则的能力。Microsoft、Bing、Microsoft Edge 与 Microsoft Rewards 仅用于说明兼容环境，相关商标归其权利人所有。

## 🤝 参与

欢迎在 [Issues](https://github.com/khtao/Microsoft-Rewards/issues) 反馈问题或建议，也欢迎 PR。提交前请跑一遍上面的测试命令；涉及界面的改动，记得顺手更新首页演示图。
