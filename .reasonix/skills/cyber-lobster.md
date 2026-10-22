---
name: cyber-lobster
description: CampusNet Guard（校园网守护）— 源码运行、打包和版本发布的入口说明
---

## CampusNet Guard

适配 Ruijie ePortal 的校园网自动认证与断网重连工具。内部 Python 包名仍是 `cyber_lobster`。当前版本见 `src/cyber_lobster/__init__.py` 和 `pyproject.toml`（两边必须一致）。

公开仓库：<https://github.com/mi179/campusnet-guard>

前身仓库（某高校校园网登录脚本）已归档，不要再往那里提交或发版。

维护者状态、平台边界和发布约定以 [docs/PROJECT_CONTEXT.md](../../docs/PROJECT_CONTEXT.md) 为准。

### 命令名

| 名称 | 用途 |
|------|------|
| `campusnet` | 推荐 CLI |
| `campusnet-guard` | 兼容 CLI |
| `cyber-lobster` | 旧命令，仍然可用 |
| `campusnet-gui` | 图形界面 |

### 源码运行

在仓库根目录：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
campusnet
```

无参数进入交互菜单。Windows 图形入口是 `gui_main.py`，打包后的 GUI 不需要本机 Python。

### 当前结构（只列维护时会碰到的入口）

```
exe_main.py                         # 打包后的 CLI / 无参数菜单
gui_main.py                         # 打包后的 GUI
build.py                            # Windows PyInstaller
scripts/windows/package.ps1         # Windows zip 和 CLI 冒烟
scripts/linux/build_deb.sh          # Debian/Ubuntu 包
scripts/macos/build_app.sh          # macOS app / DMG / ZIP，只能在 macOS 上跑
.github/workflows/ci.yml            # push / PR：测试 + 构建，不发布
.github/workflows/release.yml       # 只有 v* 标签才上传 GitHub Release
src/cyber_lobster/                  # CLI、GUI、配置、登录、开机自启
tests/
```

### 会构建的安装包

| 平台 | 文件 |
|------|------|
| Windows x64 | `campusnet-guard-windows.zip` |
| Debian / Ubuntu | `campusnet-guard_all.deb` |
| macOS Apple Silicon | `campusnet-guard-macos-apple-silicon.dmg` |
| macOS Intel | `campusnet-guard-macos-intel.dmg` |

OpenWrt / 爱快没有安装包。DEB 依赖 APT 和 `python3-tk`，不能装进 OpenWrt。软路由用源码跑 CLI。

### 发布

发版步骤在 [release.md](release.md)。不要在网页上手动上传 EXE，也不要推 `main` 来更新一个叫 `latest` 的滚动标签。那个工作流已经删除。

### 配置文件

当前默认位置：

- Windows：`%APPDATA%\cyber-lobster\config.json`
- Linux / macOS：`~/.config/cyber-lobster/config.json`

`~/.cyber_lobster_config.json` 只是旧路径，程序会迁移它，不要把它写成新的配置位置。密码不明文落盘。Windows 用 DPAPI；Linux / macOS 用本机密钥和 HMAC-SHA256。

### 菜单和账号

无参数时的终端菜单是 6 项：启动守护、切换账号、添加账号、安全下线、帮助、退出。切换账号会先下线旧号再上线新号。Windows 在重连、切换、注销时可以弹原生通知。开机自启覆盖 Windows、Linux 和 macOS。
