# 国内下载与校验

## 1. 蓝奏云下载（推荐，本次新版）

- 蓝奏云链接：[https://wwbha.lanzoue.com/b01d716nwf](https://wwbha.lanzoue.com/b01d716nwf)
- 公开提取码：`39vp`（免登录直接下载）

本次网盘安装包比 GitHub `v0.1.7` 新，窗口包含 **主页 / 高级 / 设置 / 帮助** 四个标签。网盘里每个系统对应一个 ZIP，请按顺序操作：**下载 → 核对外层 ZIP 的 SHA-256 → 解压 → 打开里面的安装包**。

> **Intel Mac 说明**：本次新版暂时没有 Intel Mac 包，Intel 处理器 Mac 请使用下方 GitHub `v0.1.7` 旧版。

## 2. 外层 ZIP 校验表（仅适用于本次蓝奏云新版）

| 系统 | 网盘实际文件名 | 解压后内容与打开方式 | 外层 ZIP 的 SHA-256 |
| --- | --- | --- | --- |
| [Windows 64 位](QUICK_START_WINDOWS.md) | `校园网守护-Windows.zip` | 全部解压，打开目录双击 `1-点我启动-校园网守护.exe` | `884302e41d9f06acff31eb7c73305371a0ba6445b7f52bdc65a162937a1ceda8` |
| [Mac（苹果芯片 M 系列）](QUICK_START_MACOS.md) | `校园网守护-Mac苹果芯.zip` | 解压后打开里面的 DMG，拖到“应用程序” | `5d61b83b11cf9de354fa031a4a3e0a5a01440d07f80a85213ff0e33ee3731d6b` |
| [Linux（Debian / Ubuntu）](LINUX_USAGE.md) | `校园网守护-Linux.zip` | 解压后安装里面的 DEB，打开“校园网守护”或运行 `campusnet-gui` | `0aa0499fd9f61a5c8a673d9b42ba7b5cb1f35e943432a4f38adb07bef711eafa` |

**Mac 文件名说明**：原文件完整名为 `校园网守护-Mac苹果芯片.zip`，蓝奏云实际显示和下载的文件名为 `校园网守护-Mac苹果芯.zip`（少一个“片”字），内容完全一致，直接按上表核对实际下载的 ZIP 即可。

## 3. 如何核对外层 ZIP

在存放 ZIP 的目录打开终端，运行对应命令。将输出的长串字符与上表逐位比对（大小写不影响结果）。**不一致请立即停止，不要解压或运行。**

- **Windows（PowerShell）**：

```powershell
Get-FileHash -Algorithm SHA256 .\校园网守护-Windows.zip
```

- **Mac（终端）**：

```bash
shasum -a 256 ./校园网守护-Mac苹果芯.zip
```

- **Linux（终端）**：

```bash
sha256sum ./校园网守护-Linux.zip
```

核对通过后再解压，详细安装和登录步骤见 [Windows 安装](QUICK_START_WINDOWS.md)、[Mac 安装](QUICK_START_MACOS.md)、[Linux 使用说明](LINUX_USAGE.md) 或 [简体中文首页](../README.zh.md)。

## 4. GitHub 旧版下载（v0.1.7，含 Intel Mac）

如需 Intel Mac 版或历史正式版，请访问 [GitHub 发布页](https://github.com/mi179/campusnet-guard/releases/latest)，展开 **Assets** 选择：

- Windows 64 位：`campusnet-guard-windows.zip`
- Mac（苹果芯片 M 系列）：`campusnet-guard-macos-apple-silicon.dmg`
- Mac（Intel 处理器）：`campusnet-guard-macos-intel.dmg`
- Debian / Ubuntu：`campusnet-guard_all.deb`

**切勿混用哈希**：GitHub `v0.1.7` 下载包必须只与同一发布页的 `.sha256` / `.sha256.txt` 文件比对，不能使用上方蓝奏云新版外层 ZIP 的 SHA-256。校验不符时请停止安装。
