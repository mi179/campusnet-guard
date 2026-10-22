# 给后续代理

产品名是 **校园网守护**，英文 **CampusNet Guard**。公开仓库是 [mi179/campusnet-guard](https://github.com/mi179/campusnet-guard)。

下面是维护者的长期偏好。没有新的明确指示时按这里做，不要再问一遍。现状和发布约定见 [docs/PROJECT_CONTEXT.md](docs/PROJECT_CONTEXT.md)。

- 优先最稳、最底层、最可靠的做法。一次请求、标准库或操作系统现成能力能解决的，不要再加常驻后台进程。
- 未经界面里的明确确认，不要改系统网络设置，包括代理、路由、DNS、TUN 和 WinHTTP。程序做不到时，给出可以复制粘贴的命令或规则，由用户自己执行。
- 在 Windows、macOS 和 Ubuntu 上，登录必须仍能与这些东西共存：代理 TUN（mihomo / Clash、sing-box）、游戏加速器或游戏 VPN 的 TUN、远程或组网工具的虚拟网卡（ToDesk、向日葵、ZeroTier、Tailscale、蒲公英、Radmin VPN、Hamachi、WireGuard、OpenVPN、Parsec、RustDesk、AnyDesk、TeamViewer），以及 VMware、Hyper-V 虚拟网卡。这些网卡占着路由时，登录仍从物理网卡发出，不禁用、不修改网卡或路由。Windows 上网卡和路由用 Win32 API 读（IfType、描述、FriendlyName、驱动名），不要解析本地化的 `ipconfig` / `route print`。
- 校园网只有 IPv4。门户通常用 `Location` 头直接跳转。不要把示例 queryString 写进程序。
- 界面保持现代、流程清楚。第一次使用先填学号、密码和运营商，并做一次真实验证。主界面是状态、登录、注销、自动重连和诊断，设置收在后面。同时保留 CLI。
- Ruijie ePortal 的成功是门户 `result` 等于 `success`，再加上一次独立的 204 探测。只看到 HTTP 200 不算成功。
- 桌面和以后的路由端共用 `src/campusnet_guard/eportal/`。这份核心只用标准库和相对导入，不要让它依赖 `requests`。
- 维护者自己合并 pull request。代理只开草稿，不要合并，也不要自行发版或改版本号。
