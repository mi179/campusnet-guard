# CampusNet Guard 校园网守护

[English](README.en.md) · [产品页](https://campusnet.journeymind.blog/) · [使用手册](docs/USER_GUIDE.md) · [反馈问题](https://github.com/mi179/campusnet-guard/issues)

连上学校 Wi-Fi 或网线后还要在网页上输账号密码才能上网？这个桌面小工具用你自己的账号帮你登录 **锐捷 Ruijie ePortal** 校园网，掉线后自动再登一次。适合宿舍、实验室里不想反复开网页登录的同学。

![新版主页：还没添加账号时的样子，四个标签为 主页 / 高级 / 设置 / 帮助](docs/images/screenshot.png)

## 下载和安装

### 支持哪些系统

| 系统 | 新版（蓝奏云） | 旧版 v0.1.7（GitHub） | 在真实校园网测过吗 |
| --- | --- | --- | --- |
| Windows 64 位 | 有 | 有 | 已测：能登录成功、外网恢复（当时没开代理 TUN） |
| Mac，苹果芯片（M 系列） | 有 | 有 | 已测：开着代理 TUN 也能登录成功、外网恢复 |
| Mac，Intel 处理器 | **暂时没有** | 有 | 没测过 |
| Debian / Ubuntu | 有 | 有 | 没测过（只有自动构建） |
| OpenWrt 等软路由 | 没有安装包 | 没有安装包 | 没测过，只能在设备上用源码跑命令行版 |

上面“已测”是用测试构建在校园网实际登录得出的；蓝奏云上这三个包本身做过下载和 SHA-256 核对，没有再逐个装一遍跑登录。

### 方式一：蓝奏云下载新版（推荐）

- 链接：[https://wwbha.lanzoue.com/b01d716nwf](https://wwbha.lanzoue.com/b01d716nwf)
- 提取码：`39vp`（不用登录）

新版比 GitHub 上的 `v0.1.7` 新，窗口有 **主页 / 高级 / 设置 / 帮助** 四个标签，日常使用不用装 Python。每个系统一个 ZIP。**先核对外层 ZIP 的 SHA-256，一致了再解压。** 不一致就停，别解压也别运行。

| 电脑 | 网盘里的文件名 | 解压后怎么打开 | 外层 ZIP 的 SHA-256 |
| --- | --- | --- | --- |
| [Windows 64 位](docs/QUICK_START_WINDOWS.md) | `校园网守护-Windows.zip` | 全部解压，打开文件夹双击 `1-点我启动-校园网守护.exe` | `884302e41d9f06acff31eb7c73305371a0ba6445b7f52bdc65a162937a1ceda8` |
| [Mac，苹果芯片 M 系列](docs/QUICK_START_MACOS.md) | `校园网守护-Mac苹果芯.zip`（原名 `校园网守护-Mac苹果芯片.zip`，网盘少显示一个“片”字，内容一样） | 解压后打开里面的 DMG，拖进“应用程序” | `5d61b83b11cf9de354fa031a4a3e0a5a01440d07f80a85213ff0e33ee3731d6b` |
| [Debian 或 Ubuntu](docs/LINUX_USAGE.md) | `校园网守护-Linux.zip` | 解压后安装里面的 DEB，打开“校园网守护”或运行 `campusnet-gui` | `0aa0499fd9f61a5c8a673d9b42ba7b5cb1f35e943432a4f38adb07bef711eafa` |

核对命令（在 ZIP 所在文件夹里运行）：

```powershell
# Windows PowerShell
Get-FileHash -Algorithm SHA256 .\校园网守护-Windows.zip
```

```bash
# Mac
shasum -a 256 ./校园网守护-Mac苹果芯.zip
# Linux
sha256sum ./校园网守护-Linux.zip
```

更多说明见[国内下载与校验](docs/MIRROR_DOWNLOADS.md)。

Mac 版没有经过苹果公证。系统拦截时，先确认来源和校验值；如果只是提示“无法验证开发者”，可以到“系统设置 → 隐私与安全性”里决定是否“仍要打开”。提示“已损坏”或“恶意软件”就别开。详见 [Mac 安装](docs/QUICK_START_MACOS.md)。

### 方式二：GitHub 旧版 v0.1.7（Intel Mac 用这个）

打开 [v0.1.7 发布页](https://github.com/mi179/campusnet-guard/releases/tag/v0.1.7)，展开 **Assets**：

| 电脑 | 下载哪个文件 | 怎么打开 |
| --- | --- | --- |
| Windows 64 位 | `campusnet-guard-windows.zip` | 全部解压，双击 `1-点我启动-校园网守护.exe` |
| Mac，苹果芯片 | `campusnet-guard-macos-apple-silicon.dmg` | 打开后拖进“应用程序” |
| Mac，Intel | `campusnet-guard-macos-intel.dmg` | 同上 |
| Debian 或 Ubuntu | `campusnet-guard_all.deb` | 在下载目录运行 `sudo apt install ./campusnet-guard_all.deb`，再运行 `campusnet-gui` |

旧版的校验值在同一页的 `.sha256` / `.sha256.txt` 文件里，**别拿上面蓝奏云的哈希去对旧版**。另外 Releases 列表里还有一个叫 `latest` 的老发布，不是最新版，别下那个。

### 方式三：从源码运行

需要 Python 3.10 或更新版本，并装好 Tk。在仓库根目录：

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows 用 .venv\Scripts\activate
python -m pip install -e .
campusnet-gui                    # 图形界面
campusnet --help                 # 命令行
```

## 怎么用

1. **先核对认证地址。** 连上校园网后，打开学校的登录网页，看浏览器地址栏：比如 `http://portal.example.edu/eportal/...`，那 `portal.example.edu` 就是认证地址（只要主机名或 IP，不要后面的路径和参数）。程序里自带的默认地址只适合部分学校，**和你学校的不一样就先改，别直接提交账号**。不确定就问学校网络中心。
2. **添加账号（新版）。** 点 **高级 → 添加账号**，填账号（界面上这一栏叫“学号”）和密码，选和登录网页上一样的运营商，把“认证服务器”一栏改成你核对过的地址，点 **保存并验证**。这一步会真的发起一次登录。
3. **确认能上网。** 提示验证通过后，用浏览器打开一个平时能访问的网站。
4. **要自动重连，** 回到 **主页** 点 **开始守护**，程序别关，可以最小化。想停就点 **停止守护**。

用的是旧版 v0.1.7？首次窗口只有“验证并保存”，**这一页不能改认证地址**，会直接用默认地址。地址对得上才填；对不上的话：

- Windows：在解压文件夹里打开 PowerShell，运行 `& '.\9-排障工具-不懂不用点.exe' setup`，按向导在“认证服务器”一项填学校地址；
- 装了命令行版的：运行 `campusnet setup`；
- 只有 Mac 图形版：先用学校网页登录，别往不认识的服务器提交账号。

旧版保存账号后，**设置** 窗口里可以再改认证服务器。旧版要自动重连就勾选 **断线后自动重连**；已经勾着的话，先取消再勾回一次才会开始检查。

## 功能

- 用你自己的账号登录锐捷 ePortal 门户，支持电信 / 移动 / 联通 / 校园网等运营商选项
- 断网检测，掉线后自动重新登录
- 多个账号保存和切换（新版“高级”页）
- 开机后自动运行并开始守护（可选）
- “检测网络”查看当前是否连得上外网；命令行有 `campusnet doctor` 看路由和代理情况
- 开着代理 / VPN 的 TUN 模式时，尽量让认证请求走物理网卡；不行就退回系统默认路线，并提示你在代理里给认证地址加直连规则
- 不改系统的 DNS、路由和代理设置；密码不明文保存（Windows 用系统 DPAPI，Mac 和 Linux 用本机用户密钥）

## 常见问题

**登录后把我另一台设备挤下线了？**
同一账号能同时在线几台由学校决定，新登录可能让别的设备掉线。不能接受中断就先别点验证。

**点“注销”“注销下线”会怎样？**
会请求断开当前校园网会话。共用网络（比如共享路由器）时可能影响别人。

**已经能上网，但添加账号提示拿不到登录参数？**
已经在线时门户可能不给参数。等下次需要网页登录时再试，不用强制下线。

**开着代理软件登录不上？**
先点“检测网络”或运行 `campusnet doctor`。只有诊断确实指向路由问题时，才在代理客户端里把**你核对过的认证地址**设成直连。开着 VPN 本身不代表有冲突。

**从旧版换到新版，账号还在吗？**
不在。两个版本的配置目录不同（旧版 `campusnet-guard`，新版 `cyber-lobster`），换版后要重新添加账号。

**配置存在哪？怎么卸载？**
Windows 在 `%APPDATA%`，Mac 在 `~/Library/Application Support/`，Linux 在 `~/.config/` 下。卸载和清理步骤见[使用手册](docs/USER_GUIDE.md#配置与卸载)。配置文件、密钥、完整的门户网址都别发给别人。

**反馈问题要写什么？**
到 [Issues](https://github.com/mi179/campusnet-guard/issues) 写清：系统、从哪下载的（蓝奏云新版 / GitHub v0.1.7 / 源码）、点了哪个按钮、看到的提示。账号、地址和完整日志请打码。

更多内容见[使用手册](docs/USER_GUIDE.md)、[Windows 安装](docs/QUICK_START_WINDOWS.md)、[Mac 安装](docs/QUICK_START_MACOS.md)、[Linux 使用说明](docs/LINUX_USAGE.md)、[使用声明](docs/DISCLAIMER.md)。项目使用 [MIT 许可证](LICENSE)。

## 开发记录

- [项目上下文与构建发布入口](docs/PROJECT_CONTEXT.md)
- [自动监控与实测结果](scripts/livetest/README-先看这个.md)：真实校园网登录的现场记录和测试范围
- [产品概览](docs/PRODUCT_OVERVIEW.md) · [产品页规划](docs/OFFICIAL_PAGE_PLAN.md) · [产品页部署](docs/PAGES_DEPLOY.md)
- 离线单元测试：`python -m unittest discover -s tests`
