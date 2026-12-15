# CampusNet Guard 校园网守护

[English](README.md) · [下载安装包](https://github.com/mi179/campusnet-guard/releases/latest) · [常见问题](docs/USER_GUIDE.md#常见问题) · [反馈问题](https://github.com/mi179/campusnet-guard/issues)

如果你连上学校的 Wi-Fi 或插好网线后，还要在网页上输入学号和密码才能上网，这个工具可以帮你登录，并在掉线后尝试重新登录。它适用于兼容 **锐捷 Ruijie ePortal** 的校园网。只用本人获准使用的账号，学校的计费、设备数量和上网规定照常生效。

## 先选你的电脑

打开上方下载页，展开 **Assets**（附件）。日常使用无需安装 Python，也不用下载 Source code 或自动监控测试包。

| 电脑 | 下载哪个文件 | 打开方式 |
| --- | --- | --- |
| [Windows 64 位](docs/QUICK_START_WINDOWS.md) | `campusnet-guard-windows.zip` | 全部解压，双击 `1-点我启动-校园网守护.exe` |
| [Mac，苹果芯片 M 系列](docs/QUICK_START_MACOS.md) | `campusnet-guard-macos-apple-silicon.dmg` | 打开磁盘映像，拖到“应用程序” |
| [Mac，Intel 处理器](docs/QUICK_START_MACOS.md) | `campusnet-guard-macos-intel.dmg` | 同上 |
| [Debian 或 Ubuntu](docs/LINUX_USAGE.md) | `campusnet-guard_all.deb` | 安装后打开“校园网守护”或运行 `campusnet-gui` |

国内网盘链接待更新。请先用上方 GitHub 下载页，[核对版本和校验值](docs/MIRROR_DOWNLOADS.md)后再运行。

## 打开后怎么用

GitHub v0.1.7 下载版首次显示“验证并保存”。当前源码和本次构建的安装包显示“主页 / 高级 / 设置 / 帮助”。请以你看到的窗口为准。

1. **直接连校园网。** 确认学校使用的认证地址。默认值 `172.16.54.18` 只适用于部分学校。地址不符或不确定时请勿提交账号，先看[如何核对学校和账号](docs/USER_GUIDE.md#登录前)。同一账号在其他设备上使用时，新登录可能让它下线。
2. **看窗口选操作。** 有“验证并保存”就填学号、密码，选学校登录页上同一个运营商，再点这个按钮。有“高级”页就选 **高级 → 添加账号 → 保存并验证**。两种操作都会真正尝试登录。
3. **确认能上网。** 等提示验证通过，再用浏览器打开平时能访问的外部网页。已经能上网时无需反复登录。
4. **需要自动重连时**，在 **主页** 点 **开始守护**。v0.1.7 首次保存或手动打开时请勾选 **断线后自动重连**，若已勾选，先取消再勾回。保留程序运行，可以最小化。只想停止重连就取消勾选或点 **停止守护**。点“注销”会请求断开当前校园网会话，可能影响共用网络的人。

## 继续阅读

- [完整使用手册](docs/USER_GUIDE.md)按界面讲解首次登录、切换账号、开机启动、排错、数据位置和卸载。
- [自动监控与实测结果](scripts/livetest/README-先看这个.md)说明如何区分网络恢复、门户登录和网卡绑定。**只在排查问题时使用。**
- [开发与验证](docs/PROJECT_CONTEXT.md)列出源码、构建和测试入口。[使用声明](docs/DISCLAIMER.md)和 [MIT 许可证](LICENSE)说明使用范围。

GitHub 上的 **v0.1.7 下载版** 和 **main 分支源码** 有不同的界面与配置目录。双端实测使用测试版，当前源码的安装包尚未发布到 GitHub Releases。反馈时请说明你点了哪个按钮以及看到的提示，隐藏学号、地址和完整日志。
