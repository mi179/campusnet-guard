# CampusNet Guard 项目上下文

> 更新日期：2026-12-15。本文给维护者和后续开发会话使用，记录当前真实状态、关键决策、已知限制和继续工作的入口。

## 当前状态

- GitHub 最新正式标签为 `v0.1.7`，发布附件中 DEB 的包版本仍为 0.1.6。main 与该标签的界面和配置目录不同，参见[使用手册](USER_GUIDE.md)
- 正式发布页：<https://github.com/mi179/campusnet-guard/releases/tag/v0.1.7>
- 最新下载页：<https://github.com/mi179/campusnet-guard/releases/latest>
- 当前支持的安装包：Windows x64、Debian/Ubuntu（架构无关 DEB）、macOS Apple Silicon、macOS Intel
- OpenWrt / 爱快等软路由只支持在设备上用源码跑 CLI，没有 ipk 或其它路由安装包
- Python 包版本同时维护在 `pyproject.toml` 与 `src/cyber_lobster/__init__.py`
- [双端测试记录与范围](../scripts/livetest/README-先看这个.md)包括 macOS 开启 v2rayN TUN 的自动启动与登录，以及 Windows 无活跃 TUN 时的手动启动与登录。两端均有门户确认成功和外网恢复证据。

Windows Auto v4 曾将 IPv4 接口索引按相反字节序显示。摘要现在用登录当时的快照比对两种读法，只有唯一匹配时才显示名称。未捕获请求或匹配有歧义时，不根据外网状态推断登录出口。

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

macOS 自动构建包目前是临时签名，没有 Apple Developer ID 签名与公证。安装前先核对来源和同一版本的 SHA-256。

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

- Windows、Linux、macOS 共用 `src/cyber_lobster/gui.py`。
- Linux 高 DPI/小屏显示已经处理：窗口按屏幕尺寸适配，Treeview 行高按实际字体计算。
- Windows 开机启动使用当前用户注册表 `HKCU Run`。
- Linux 使用 `~/.config/autostart/campusnet-guard.desktop`。
- macOS 使用 `~/Library/LaunchAgents/blog.journeymind.campusnet-guard.plist`。
- Linux DEB 安装 `python3-tk`，并提供应用菜单入口 `campusnet-gui`。

## 名称与兼容性边界

- 产品名：CampusNet Guard
- 推荐 CLI：`campusnet`
- 兼容 CLI：`campusnet-guard`、`cyber-lobster`
- 内部 Python 包：`cyber_lobster`
- 历史配置目录：`cyber-lobster`

暂不直接重命名内部包和配置目录，以免破坏已有用户配置与旧命令。

## 代理、VPN 与 TUN 现状

这是当前最重要的待完善兼容性问题。

### 已完成

- `src/cyber_lobster/network.py` 联网探针显式使用 `ProxyHandler({})` 与 `_NoRedirect` 禁用环境代理和系统代理，并拒绝将门户 200 HTML 误判为“外网已连通”（探针代理误判已修）。
- ePortal 登录与注销使用 `requests.Session`，设置 `trust_env = False`，且传输层只重试未建连阶段（绝不重放已发出的凭据请求）。
- `src/cyber_lobster/portal_binding.py` 已实现认证目标路由与出口接口只读查询：
  - 动态查询认证服务器 `host` 当前路由，识别 `utun`、`tun`、Wintun 等虚拟接口及 `198.18.0.0/15` Fake-IP 域名解析劫持，并在路由表中挑选可用物理网卡出口；Windows 通过 `Get-NetAdapter -Physical` 与 `Virtual`/`Status` 元数据校验物理网卡资格；
  - 认证请求与 `detect_query_string` 通过自定义 `PortalDirectHTTPAdapter` 按单次建连实际解析到的候选目标地址及地址族查询路由，并在建连前对 socket 绑定物理网卡：macOS `IP_BOUND_IF` / `IPV6_BOUND_IF`、Linux `SO_BINDTODEVICE`、Windows `IP_UNICAST_IF`（网络字节序）/ `IPV6_UNICAST_IF`（主机字节序）；
  - `doctor` 与 GUI 的只读检查仅对未连接 socket 做本地绑定选项干跑（区分“本地选项测试通过”与“实际建连回退”）；实际绑定失败（如旧版 Linux 内核或受限容器/沙箱拒绝 `SO_BINDTODEVICE`、Fake-IP 劫持、或绑定物理口后 `connect` 不可达）时按候选地址自动回退系统默认路由。`campusnet doctor` 保留完整路由诊断。GUI 在离线时简要说明认证路径，登录或重连失败且发生回退时才给出按当前 `host` 生成的 `DIRECT` 建议。
- `doctor` 会检测代理环境变量、常见 `tun`、`utun`、Wintun、Clash、sing-box、Xray 等虚拟接口以及认证目标路由与物理网卡绑定选项状态。
- 全流程只读，绝不自动关闭代理、VPN、TUN，也绝不修改系统路由、DNS 或代理。
- macOS、Linux、Windows 三平台路由识别、`setsockopt` 参数构造与绑定失败回退均已通过可注入替身的单元测试覆盖（无需真实网卡或改路由）。
- 2026-12-15 已在 macOS 开启 v2rayN TUN 时验证。系统为认证服务器选择 `utun7`，App 取公钥和登录时的源网卡与内核绑定均为 `en0`，两次请求都没有回退。门户返回登录成功，随后外网恢复。第一次未取得认证参数时没有提交账号。这一轮未触发 Fake-IP 或绑定失败。

### 已知限制

- `trust_env = False` 只能绕过普通代理配置；应用级 socket 绑定物理网卡属于尽力直连，仍不能完全替代代理客户端中的排除路由 / `DIRECT` 规则。
- 旧版 Linux 内核（< 5.7）或受限容器/沙箱环境可能拒绝普通用户调用 `SO_BINDTODEVICE`（`PermissionError`），程序捕获后会自动回退默认路由并提示添加 `DIRECT` 规则。
- 暂不支持带作用域（`%zone`）的链路本地 IPv6 认证服务器地址。
- 当认证服务器配置为域名且被代理客户端劫持为 `198.18.0.0/15` Fake-IP 时，单靠绑定物理网卡无法获知真实认证服务器 IP，程序会跳过物理绑定并提示为该域名配置 `DOMAIN,<域名>,DIRECT`。
- 尚未在真实 macOS Shadowrocket TUN 与 Windows Wintun 现场校园网环境中完成端到端真机回归验证。

### 当前用户侧建议

正常联网时无需改代理配置。若认证失败且诊断指出代理干扰，可在代理客户端中把认证服务器配置为直连。例如

```text
IP-CIDR,172.16.54.18/32,DIRECT,no-resolve
```

认证地址因学校而异，应以账号配置中的 `host` 为准，不应把示例地址硬编码成所有学校的规则。

macOS 可用以下命令查看系统为该目标选择的路由。

```bash
route -n get <认证服务器IP> | grep interface
```

`utun*` 说明系统路由指向虚拟网卡。App 可以另外绑定物理接口，核对实际出口时要看本轮监控的登录请求源网卡和内核绑定。物理网卡名称随设备而异。

### 下一步验证建议

“校园网强制直连”（路由诊断 + 三平台物理网卡 socket 绑定 + 失败回退与 `DIRECT` 提示 + 三平台可注入单测）与“联网探针禁代理”均已实现落地，保持默认安全且不修改任何系统全局设置：

1. 在真实 macOS Shadowrocket / Clash TUN 与 Windows Wintun 校园网现场核验绑定直连与回退提示体验。
2. 复查正常联网时 GUI 是否保持简洁，绑定不可用且外网不通时是否给出有针对性的 `DIRECT` 提示。

## 安全与产品原则

- 密码不明文落盘。
- Windows 使用 DPAPI；Linux/macOS 使用当前用户本地密钥保护。
- 不收集遥测、密码、cookie 或 token。
- 不绕过校园网认证、不破解、不共享账号、不突破在线数量限制。
- 不自动修改系统代理、VPN、TUN、路由或 DNS。
- 普通用户优先 GUI，服务器和排障场景保留 CLI。

## 后续工作优先级

1. 找真实 macOS Shadowrocket TUN 与 Windows Wintun 环境做现场验证。
2. 配置 Apple Developer ID 签名和公证。
3. 增加 Windows、Linux、macOS GUI smoke test 与发布截图。
4. 再考虑自动更新、CLI `--json` 和 GUI 首次使用向导。
