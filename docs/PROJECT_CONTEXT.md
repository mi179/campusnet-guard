# CampusNet Guard 项目上下文

> 更新日期：2026-10-22。本文给维护者和后续开发会话使用，记录当前真实状态、关键决策、已知限制和继续工作的入口。

## 当前状态

- 当前正式版本：`v0.1.6`
- 正式发布页：<https://github.com/mi179/campusnet-guard/releases/tag/v0.1.6>
- 最新下载页：<https://github.com/mi179/campusnet-guard/releases/latest>
- 当前支持的安装包：Windows x64、Debian/Ubuntu（架构无关 DEB）、macOS Apple Silicon、macOS Intel
- OpenWrt / 爱快等软路由只支持在设备上用源码跑 CLI，没有 ipk 或其它路由安装包
- Python 包版本同时维护在 `pyproject.toml` 与 `src/campusnet_guard/__init__.py`
- 最近一次完整本地测试：123 项 `unittest` 通过

## 已发布安装包

| 平台 | 发布文件 | 说明 |
|------|----------|------|
| Windows | `campusnet-guard-windows.zip` | GUI EXE + CLI 排障工具 |
| Debian / Ubuntu | `campusnet-guard_all.deb` | 架构无关 DEB，包含 GUI、CLI、桌面入口和 systemd 用户服务 |
| macOS Apple Silicon | `campusnet-guard-macos-apple-silicon.dmg` / `.zip` | 原生 `arm64` 应用 |
| macOS Intel | `campusnet-guard-macos-intel.dmg` / `.zip` | 原生 `x86_64` 应用 |

Linux 一键安装：

```bash
curl -fsSL https://raw.githubusercontent.com/mi179/campusnet-guard/main/scripts/linux/install_deb.sh | bash
```

macOS 自动构建包目前是临时签名，没有 Apple Developer ID 签名与公证。首次打开可能需要在 Finder 中按住 Control 点击应用并选择“打开”。

## 构建与发布入口

| 目标 | 入口 |
|------|------|
| Windows EXE | `python build.py` |
| Linux DEB | `bash scripts/linux/build_deb.sh` |
| Linux 一键安装器 | `scripts/linux/install_deb.sh` |
| macOS APP/DMG/ZIP | `bash scripts/macos/build_app.sh`（只能在 macOS 构建） |
| macOS ICNS | `scripts/macos/create_icns.py` |
| 测试与构建 | `.github/workflows/ci.yml`（push / pull request，只上传 artifact） |
| 正式发布工作流 | `.github/workflows/release.yml`（只在 `v*` 标签创建 GitHub Release） |

发布约定：

1. 推送 `main` 或打开 pull request 时，CI 跑单元测试并构建 Windows、Debian/Ubuntu、macOS Apple Silicon、macOS Intel。产物留在 Actions，不发布。
2. 只有推送 `v*` 标签才会创建 GitHub Release 并上传安装包。不含连字符的稳定标签成为 GitHub Latest；名字里含连字符的标签是 prerelease，不抢 Latest。
3. 下载页只指向 `https://github.com/mi179/campusnet-guard/releases/latest`。不再用滚动的 `latest` 标签跟随 main。
4. 历史上 `latest-windows.yml` 曾叫 Latest Windows，后来改名为 Latest Packages，每次推 main 都强制移动 `latest` 标签并把它标成 GitHub Latest，因此它和 `v0.1.6` 并列。该工作流已删除。`自动打包发布` 是 `release.yml` 的旧名字，不是另一条流水线。
5. macOS 使用 GitHub 的 `macos-15` 与 `macos-15-intel` Runner；Cairo 用于把 SVG 图标转换成 ICNS。
6. 发布前必须核对实际附件，不以工作流绿色状态代替验包。
7. Windows 打包后的 CLI 冒烟会跑 `--help`。GitHub 的 Windows runner 把重定向输出当成 cp1252，中文帮助会抛出 `UnicodeEncodeError`。这个异常是 `ValueError` 的子类，旧的 Build Packages 分支把它收成「配置文件格式无效」。入口现在只把 stdout/stderr 的错误策略放宽为 `backslashreplace`，不改控制台代码页。

## GUI 与启动行为

- Windows、Linux、macOS 共用 `src/campusnet_guard/gui.py`。
- 创建 Tk 之前声明 Per-Monitor DPI（失败再退到系统级和 `SetProcessDPIAware`）。Tk 的缩放用 `winfo_fpixels('1i') / 72`。Windows 打包清单声明 `dpiAware` 为 `true/PM`、`dpiAwareness` 为 `PerMonitorV2`。字体用系统字体的磅值（Windows 优先微软雅黑 UI，其次 Segoe UI），不用像素字号。
- 主窗口和设置放在可滚动区域里，诊断日志自己有滚动条。初始高度不超过屏幕的 85%，可以拉大缩小。最小大约 360×420，但不会比当前窗口更大。
- 界面用 ttk 的 clam 引擎画浅色和深色。启动时读 Windows 的 `AppsUseLightTheme`、macOS 的 `AppleInterfaceStyle`，以及 Linux 的 GNOME color-scheme、GTK 主题或 KDE `ColorScheme`。没有用 sv-ttk 或 ttkbootstrap：它们带主题文件，而 Debian 包只依赖 `python3-tk`，现有的 Windows / macOS / deb 打包放不进去。
- Windows 开机启动使用当前用户注册表 `HKCU Run`。
- Linux 使用 `~/.config/autostart/campusnet-guard.desktop`。
- macOS 使用 `~/Library/LaunchAgents/blog.journeymind.campusnet-guard.plist`。
- Linux DEB 安装 `python3-tk`，并提供应用菜单入口 `campusnet-gui`。

## 名称与兼容性边界

- 产品名：校园网守护 / CampusNet Guard
- 推荐 CLI：`campusnet`
- 兼容 CLI：`campusnet-guard`、`cyber-lobster`
- Python 包：`campusnet_guard`
- 配置目录：`campusnet-guard`（Windows `%APPDATA%`，Linux `~/.config` 或 `XDG_CONFIG_HOME`，macOS `~/Library/Application Support`）
- 旧目录 `cyber-lobster`、`~/.cyber_lobster_config.json`、`~/.cyber_lobster_key` 以及环境变量 `CYBER_LOBSTER_CONFIG` 只作为迁移来源。读到旧 DPAPI 上下文 `cyber-lobster:{user_id}` 后，改写成 `campusnet-guard:{user_id}`。

## 维护者的长期偏好

给后续代理的同一份约定写在仓库根目录的 [AGENTS.md](../AGENTS.md)。这里只保留短的中文记录：

- 产品名是校园网守护 / CampusNet Guard。
- 优先最稳、最底层、最可靠的做法，不为了方便多开后台进程。
- 未经界面里的明确确认，不改系统网络设置；做不到就提供可复制的命令或规则。
- Windows、macOS、Ubuntu 上都要能和代理 TUN（mihomo / Clash、sing-box）、游戏 VPN 的 TUN，以及 VMware、Hyper-V 网卡一起工作。
- 校园网只有 IPv4，门户通常用 `Location` 头跳转。
- 界面要现代、流程清楚，并且保留 CLI。
- Ruijie ePortal 成功必须是 `result` 等于 `success`，再加一次独立的 204 探测，不能只看 HTTP 200。
- 桌面和路由端共用标准库里的 `src/campusnet_guard/eportal/`。
- 维护者自己合并 pull request。

## 代理、VPN 与 TUN

登录先看系统路由和网卡，选出还能连上门户的物理网卡地址，并把登录和 204 探测从那个源地址发出。`requests` 会话关闭 `trust_env`，探测用空的 `ProxyHandler`，两者都不跟环境代理走。

Windows 上这一步走 `GetAdaptersAddresses`、`GetIpForwardTable2` 和 `GetBestRoute2`，直接拿接口索引、IfType、IPv4 和网关。不再把本地化的 `ipconfig` / `route print` 当主路径。API 失败，或者结果里一块物理网卡都没有时，才退回文本，并且按 OEM 代码页解码（简体中文是 cp936）。Linux 和 macOS 仍解析 `ip route`、`ifconfig` 和 `netstat -rn`。

虚拟网卡先看名称、描述和驱动名，再看 IfType。Windows 的驱动名来自网卡类注册表的 ComponentId 和 DriverDesc，只读，不改网卡、不改路由。远程和组网工具包括 ToDesk、向日葵、ZeroTier、Tailscale、蒲公英、Radmin VPN、Hamachi、WireGuard、OpenVPN（TAP-Windows、tap0901、ovpn-dco）、Parsec、RustDesk、AnyDesk、TeamViewer，以及常见游戏加速器。FriendlyName 即使是「以太网 2」，只要描述或驱动对得上，仍然排除。单独一个「Oray」不算向日葵或蒲公英。不是以太网（IfType 6）或 802.11（IfType 71）的接口，以及 IfType 23 / 53 / 131，默认当虚拟网卡。其余以太网和 WLAN，只要有可用 IPv4 和网关，就算物理网卡；静态地址也算，不要求 DHCP 标志。Linux 和 macOS 用同一套名称（例如 `tailscale0`、`wg0`、`ham0`、`zt…`、`utun`）。这些网卡如果占着默认路由、拆分路由，或覆盖 `172.16.0.0/12`、`10.0.0.0/8`，登录源地址和 wlanuserip 仍然只用物理网卡。程序不禁用任何网卡。

会因此排除、并且不会拿来当登录源地址的还包括：mihomo 默认设备名 `Meta`、Clash、sing-box、`tun` / `utun`，以及 VMware `vmnet`、Hyper-V `vEthernet`、VirtualBox。空闲的虚拟网卡会写进诊断，但不会被说成失败原因。门户如果写成数字 IPv4，就不会被 fake-ip（`198.18.0.0/15`）换掉。

TUN 占着更具体的默认路由时，仍然从物理网卡的源地址发起连接。若路由落在 sing-box 风格的 TUN 上，而且这个连接还是失败，诊断会写明是 `strict_route`，并同时给出两套可复制配置：sing-box 的 `route_exclude_address` 加 `ip_cidr` → `direct`，以及 mihomo 的 `tun.route-exclude-address` 加 `IP-CIDR,DIRECT,no-resolve`。mihomo 的 `Meta` 不会被说成 strict_route。程序不执行这些配置，也不改路由、DNS 或系统代理。

给人看的诊断先是一行结论，后面最多三条大白话，不写 wlanuserip、路由、源地址。认出来的工具会写进结论，例如「ToDesk、ZeroTier 的虚拟网卡没有挡路」；没有认出来的就仍写「代理和虚拟网卡没有挡路」。原来的网卡、地址和可复制配置整段留在「技术细节」下面。登录是否成功、选哪块网卡，都不因这段文案改变。sing-box 的 strict_route 文案保持原样。

单元测试用录下来的 `route print`、`ipconfig /all`、`ip route` 和 `netstat -rn` 夹具覆盖 Windows、Linux 和 macOS，另有 cp936 字节的中文 `ipconfig` / `route print`。CI 能证明解析、选路和结构体偏移。它不能代替一台开着 TUN 的 Windows 校园网机器，也不能证明 Per-Monitor DPI 在真机上不再发糊。

## 安全与产品原则

- 密码不明文落盘。
- Windows 使用 DPAPI；Linux/macOS 使用当前用户本地密钥保护。
- 不收集遥测、密码、cookie 或 token。
- 不绕过校园网认证、不破解、不共享账号、不突破在线数量限制。
- 不自动修改系统代理、VPN、TUN、路由或 DNS。
- 普通用户优先 GUI，服务器和排障场景保留 CLI。

## 后续工作优先级

1. 在真实的 Windows 校园网核对：ToDesk、向日葵、ZeroTier、Tailscale 等虚拟网卡占着路由时，登录仍从物理网卡发出。CI 夹具不能代替这一步，也不能证明 Per-Monitor 清单已经消除窗口发糊。sing-box 的 strict_route 仍要真机确认。
2. 配置 Apple Developer ID 签名和公证。
3. 再考虑自动更新和 CLI `--json`。
