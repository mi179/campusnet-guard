# CampusNet Guard

[简体中文](README.md) · [Product page](https://campusnet.journeymind.blog/) · [User guide (Chinese)](docs/USER_GUIDE.md) · [Report an issue](https://github.com/mi179/campusnet-guard/issues)

A small desktop app for students on **Ruijie ePortal** campus networks: it signs in with your own account (the web page that asks for your ID and password after you join campus Wi-Fi or Ethernet) and signs in again after a disconnect.

![The newer build's Home tab before any account is added; tabs are 主页 / 高级 / 设置 / 帮助 (Home / Advanced / Settings / Help)](docs/images/screenshot.png)

## Download and install

### Supported systems

| System | Newer build (Lanzou Cloud) | Older v0.1.7 (GitHub) | Tested on a real campus network? |
| --- | --- | --- | --- |
| Windows 64-bit | Yes | Yes | Tested: sign-in succeeded and internet came back (no proxy TUN active) |
| Mac, Apple silicon (M-series) | Yes | Yes | Tested: sign-in succeeded with a proxy TUN running, internet came back |
| Mac, Intel | **Not yet** | Yes | Not tested |
| Debian / Ubuntu | Yes | Yes | Not tested (CI builds only) |
| OpenWrt and other soft routers | No package | No package | Not tested; only the command-line version from source |

"Tested" means a test build signed in on a real campus network. The three Lanzou packages themselves were downloaded and their SHA-256 checked, but not installed again for a sign-in test.

### Option 1: newer build via Lanzou Cloud (recommended)

- Link: [https://wwbha.lanzoue.com/b01d716nwf](https://wwbha.lanzoue.com/b01d716nwf)
- Passcode: `39vp` (no login needed)

This build is newer than GitHub `v0.1.7` and has four tabs: **主页 / 高级 / 设置 / 帮助** (Home / Advanced / Settings / Help). No Python needed. One ZIP per system. **Check the outer ZIP's SHA-256 before extracting.** If it does not match, stop.

| System | File name on the mirror | After extracting | Outer ZIP SHA-256 |
| --- | --- | --- | --- |
| [Windows 64-bit](docs/QUICK_START_WINDOWS.md) | `校园网守护-Windows.zip` | Extract all, open the folder, run `1-点我启动-校园网守护.exe` | `884302e41d9f06acff31eb7c73305371a0ba6445b7f52bdc65a162937a1ceda8` |
| [Mac, Apple silicon](docs/QUICK_START_MACOS.md) | `校园网守护-Mac苹果芯.zip` (original name `校园网守护-Mac苹果芯片.zip`; the mirror drops the last character `片`, same content) | Extract, open the DMG inside, drag the app into Applications | `5d61b83b11cf9de354fa031a4a3e0a5a01440d07f80a85213ff0e33ee3731d6b` |
| [Debian or Ubuntu](docs/LINUX_USAGE.md) | `校园网守护-Linux.zip` | Extract, install the DEB inside, then open 校园网守护 or run `campusnet-gui` | `0aa0499fd9f61a5c8a673d9b42ba7b5cb1f35e943432a4f38adb07bef711eafa` |

Hash commands (run in the folder with the ZIP):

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

More in [Mirror downloads & verification](docs/MIRROR_DOWNLOADS.md) (Chinese).

The Mac app is not notarized. If macOS blocks it, check the source and hash first. If it only says the developer cannot be verified, you can decide in System Settings → Privacy & Security whether to "Open Anyway". If it says the app is damaged or malware, do not open it.

### Option 2: older GitHub release v0.1.7 (use this on an Intel Mac)

Open the [v0.1.7 release page](https://github.com/mi179/campusnet-guard/releases/tag/v0.1.7) and expand **Assets**:

| System | File | Next step |
| --- | --- | --- |
| Windows 64-bit | `campusnet-guard-windows.zip` | Extract all, run `1-点我启动-校园网守护.exe` |
| Mac, Apple silicon | `campusnet-guard-macos-apple-silicon.dmg` | Drag into Applications |
| Mac, Intel | `campusnet-guard-macos-intel.dmg` | Same |
| Debian or Ubuntu | `campusnet-guard_all.deb` | In the download folder run `sudo apt install ./campusnet-guard_all.deb`, then `campusnet-gui` |

Checksums for v0.1.7 are the `.sha256` / `.sha256.txt` files on the same page. **Do not compare them with the Lanzou hashes above.** The release list also contains an old release tagged `latest`; it is not the newest version, skip it.

### Option 3: run from source

Python 3.10 or newer with Tk. At the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -e .
campusnet-gui                    # GUI
campusnet --help                 # CLI
```

## How to use

The interface is in Chinese.

1. **Check your portal address first.** On campus, open your school's sign-in page and look at the address bar. For `http://portal.example.edu/eportal/...` the portal address is `portal.example.edu` (host name or IP only, no path or parameters). The built-in default only fits some schools. **If yours is different, change it before submitting your account.** Ask campus IT if unsure.
2. **Add an account (newer build).** Go to **高级 → 添加账号** (Advanced → Add account). Fill in your account (the field is labelled 学号, student ID) and password, pick the same provider (运营商) as on the portal, set 认证服务器 (portal server) to the address you checked, then click **保存并验证** (Save and verify). This sends a real sign-in.
3. **Check the internet** by opening a site you normally use.
4. **For auto-reconnect,** click **开始守护** (Start guarding) on the Home tab and keep the app running (minimizing is fine). **停止守护** stops it.

On the older v0.1.7, the first screen only has **验证并保存** and **cannot change the portal address**; it uses the default. If the default does not match your school:

- Windows: open PowerShell in the extracted folder and run `& '.\9-排障工具-不懂不用点.exe' setup`, then enter your school's address at 认证服务器;
- With the CLI installed: run `campusnet setup`;
- Mac GUI only: use the school's web page; do not submit your account to an unknown server.

After an account is saved, the v0.1.7 **设置** (Settings) window lets you change the portal server. For auto-reconnect in v0.1.7, tick **断线后自动重连**; if it already looks ticked, untick and tick it again so checking actually starts.

## Features

- Signs in to Ruijie ePortal with your own account; provider options: China Telecom / China Mobile / China Unicom / campus network
- Detects disconnects and signs in again
- Saves several accounts and switches between them (Advanced tab, newer build)
- Optional: start at login and begin guarding
- 检测网络 (Check network) shows whether the internet is reachable; `campusnet doctor` shows routing and proxy details
- With a proxy/VPN in TUN mode, it tries to send portal requests through the physical network adapter; if that fails it falls back to the default route and suggests a direct rule for the portal address in your proxy client
- Does not change system DNS, routes or proxy settings; passwords are not stored in plain text (Windows DPAPI, local user key on Mac and Linux)

## FAQ

**Signing in kicked my other device off?**
Your school decides how many devices can use one account at once. A new sign-in may disconnect another one.

**What do 注销 / 注销下线 (Log out) do?**
They ask the portal to end the current session, which may affect others on a shared connection.

**Already online, but adding the account says it cannot get login parameters?**
The portal may not hand them out while you are online. Try again next time the portal asks you to sign in.

**Cannot sign in with a proxy running?**
Run 检测网络 or `campusnet doctor` first. Only if diagnostics point to routing, set **your verified portal address** to DIRECT in the proxy client. A running VPN alone does not prove a conflict.

**Moving from v0.1.7 to the newer build — is my account kept?**
No. They use different settings folders (`campusnet-guard` vs `cyber-lobster`). Add the account again.

**Where are settings stored? How do I uninstall?**
Under `%APPDATA%` on Windows, `~/Library/Application Support/` on Mac, `~/.config/` on Linux. See the [user guide](docs/USER_GUIDE.md#配置与卸载) (Chinese). Keep settings files, keys and full portal URLs private.

**What to include in an issue?**
On [Issues](https://github.com/mi179/campusnet-guard/issues): OS, download source (Lanzou newer build / GitHub v0.1.7 / source), the button you clicked, and the message you saw. Redact account, address and full logs.

More (Chinese): [user guide](docs/USER_GUIDE.md), [Windows](docs/QUICK_START_WINDOWS.md), [Mac](docs/QUICK_START_MACOS.md), [Linux](docs/LINUX_USAGE.md), [terms of use](docs/DISCLAIMER.md). Licensed under [MIT](LICENSE).

## Development notes

- [Project context, build and release entry points](docs/PROJECT_CONTEXT.md)
- [Live monitoring and field results](scripts/livetest/README-先看这个.md): what the real campus sign-in tests covered
- [Product overview](docs/PRODUCT_OVERVIEW.md) · [Product page plan](docs/OFFICIAL_PAGE_PLAN.md) · [Product page deployment](docs/PAGES_DEPLOY.md)
- Offline unit tests: `python -m unittest discover -s tests`
