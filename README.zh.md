# CampusNet Guard 校园网守护

[English](README.md) · [国内网盘下载](docs/MIRROR_DOWNLOADS.md) · [GitHub 旧版下载](https://github.com/mi179/campusnet-guard/releases/latest) · [常见问题](docs/USER_GUIDE.md#常见问题) · [反馈问题](https://github.com/mi179/campusnet-guard/issues)

如果你连上学校的 Wi-Fi 或插好网线后，还要在网页上输入学号和密码才能上网，这个工具可以帮你登录，并在掉线后尝试重新登录。它适用于兼容 **锐捷 Ruijie ePortal** 的校园网。只用本人获准使用的账号，学校的计费、设备数量和上网规定照常生效。

## 先选你的电脑

### 国内蓝奏云下载（推荐，新版）

- 蓝奏云链接：[https://wwbha.lanzoue.com/b01d716nwf](https://wwbha.lanzoue.com/b01d716nwf)
- 公开提取码：`39vp`（免登录）

本次网盘包比 GitHub `v0.1.7` 新，窗口为 **主页 / 高级 / 设置 / 帮助** 四个标签，日常使用无需安装 Python。每个系统对应一个 ZIP，**先核对外层 ZIP 的 SHA-256，一致后再解压并打开**。**Intel Mac 暂时没有本次新版**，请改用下方 GitHub 旧版。

| 电脑 | 网盘实际文件名 | 解压后打开方式 | 外层 ZIP 的 SHA-256 |
| --- | --- | --- | --- |
| [Windows 64 位](docs/QUICK_START_WINDOWS.md) | `校园网守护-Windows.zip` | 全部解压，打开解压目录双击 `1-点我启动-校园网守护.exe` | `884302e41d9f06acff31eb7c73305371a0ba6445b7f52bdc65a162937a1ceda8` |
| [Mac，苹果芯片 M 系列](docs/QUICK_START_MACOS.md) | `校园网守护-Mac苹果芯.zip`（原文件 `校园网守护-Mac苹果芯片.zip`，网盘少显示一个“片”字，内容一致） | 解压后打开里面的 DMG，拖到“应用程序” | `5d61b83b11cf9de354fa031a4a3e0a5a01440d07f80a85213ff0e33ee3731d6b` |
| [Debian 或 Ubuntu](docs/LINUX_USAGE.md) | `校园网守护-Linux.zip` | 解压后安装里面的 DEB，打开“校园网守护”或运行 `campusnet-gui` | `0aa0499fd9f61a5c8a673d9b42ba7b5cb1f35e943432a4f38adb07bef711eafa` |

校验命令见[国内下载与校验](docs/MIRROR_DOWNLOADS.md)。校验不符请立即停止，不要解压或运行。

### GitHub 旧版下载（v0.1.7，含 Intel Mac）

如需 Intel Mac 版或从 GitHub 获取旧版，打开 [GitHub 发布页](https://github.com/mi179/campusnet-guard/releases/latest) 展开 **Assets**（附件）。不用下载 Source code 或自动监控测试包。

| 电脑 | 下载哪个文件 | 打开方式 |
| --- | --- | --- |
| [Windows 64 位](docs/QUICK_START_WINDOWS.md) | `campusnet-guard-windows.zip` | 全部解压，双击 `1-点我启动-校园网守护.exe` |
| [Mac，苹果芯片 M 系列](docs/QUICK_START_MACOS.md) | `campusnet-guard-macos-apple-silicon.dmg` | 打开磁盘映像，拖到“应用程序” |
| [Mac，Intel 处理器](docs/QUICK_START_MACOS.md) | `campusnet-guard-macos-intel.dmg` | 同上 |
| [Debian 或 Ubuntu](docs/LINUX_USAGE.md) | `campusnet-guard_all.deb` | 安装后打开“校园网守护”或运行 `campusnet-gui` |

**勿混用哈希**：GitHub `v0.1.7` 下载包请只核对同页对应的 `.sha256` / `.sha256.txt` 文件，不要拿上方蓝奏云新版外层 ZIP 的哈希去核对 GitHub 旧版。

## 打开后怎么用

国内网盘新版与当前源码安装包显示 **主页 / 高级 / 设置 / 帮助** 四个标签；GitHub `v0.1.7` 旧版首次显示“验证并保存”。请以你看到的窗口为准。

1. **直接连校园网。** 确认学校使用的认证地址。默认值 `172.16.54.18` 只适用于部分学校。地址不符或不确定时请勿提交账号，先看[如何核对学校和账号](docs/USER_GUIDE.md#登录前)。同一账号在其他设备上使用时，新登录可能让它下线。
2. **看窗口选操作。** 有“高级”页（蓝奏云新版）就选 **高级 → 添加账号 → 保存并验证**。只有“验证并保存”（GitHub `v0.1.7` 旧版）就填学号、密码，选学校登录页上同一个运营商，再点这个按钮。两种操作都会真正尝试登录。
3. **确认能上网。** 等提示验证通过，再用浏览器打开平时能访问的外部网页。已经能上网时无需反复登录。
4. **需要自动重连时**，在 **主页** 点 **开始守护**。`v0.1.7` 旧版首次保存或手动打开时请勾选 **断线后自动重连**，若已勾选，先取消再勾回。保留程序运行，可以最小化。只想停止重连就取消勾选或点 **停止守护**。点“注销”会请求断开当前校园网会话，可能影响共用网络的人。

## 继续阅读

- [完整使用手册](docs/USER_GUIDE.md)按界面讲解首次登录、切换账号、开机启动、排错、数据位置和卸载。
- [国内下载与校验](docs/MIRROR_DOWNLOADS.md)提供蓝奏云入口、三系统外层 ZIP 校验命令与旧版区分说明。
- [自动监控与实测结果](scripts/livetest/README-先看这个.md)说明如何区分网络恢复、门户登录和网卡绑定。**只在排查问题时使用。**
- [开发与验证](docs/PROJECT_CONTEXT.md)列出源码、构建和测试入口。[使用声明](docs/DISCLAIMER.md)和 [MIT 许可证](LICENSE)说明使用范围。

GitHub 上的 **v0.1.7 旧版** 和 **国内网盘新版 / main 分支源码** 有不同的界面与配置目录；当前源码构建尚未发布到 GitHub Releases。反馈时请说明你用的下载来源、点了哪个按钮以及看到的提示，隐藏学号、地址和完整日志。
