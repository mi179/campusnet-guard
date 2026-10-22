# CampusNet Guard macOS 使用说明

## 安装

1. Apple Silicon（M1/M2/M3/M4/M5）下载 `campusnet-guard-macos-apple-silicon.dmg`。
2. Intel Mac 下载 `campusnet-guard-macos-intel.dmg`。
3. 打开 DMG，将 **CampusNet Guard** 拖入 **Applications**。
4. 从“应用程序”中打开 CampusNet Guard。

## 首次打开的安全提示

当前自动构建版本没有 Apple Developer ID 公证。若 macOS 阻止打开：

1. 在 Finder 的“应用程序”中找到 CampusNet Guard。
2. 按住 Control 点击应用，选择“打开”。
3. 在确认窗口中再次选择“打开”。

请只使用 GitHub Releases 或项目官网提供的安装包，并核对对应的 SHA-256 文件。

## 使用

第一次打开先填写学号、密码和运营商，点“验证并保存”。只有门户返回 success，并且外网探测通过，才会保存。之后主界面看在线或离线，可以登录、注销、打开断线后自动重连，以及查看诊断。认证服务器和开机自动运行在“设置”里。

配置默认保存在 `~/Library/Application Support/campusnet-guard/config.json`，密码使用同目录下的本地密钥保护。旧的 `cyber-lobster` 配置会在读取时迁移。
