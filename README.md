# CampusNet Guard · 校园网守护

**[简体中文使用说明](README.zh.md)** · [Windows](docs/QUICK_START_WINDOWS.md) · [macOS](docs/QUICK_START_MACOS.md) · [Linux](docs/LINUX_USAGE.md) · [Downloads](https://github.com/mi179/campusnet-guard/releases/latest)

CampusNet Guard signs in to compatible **Ruijie ePortal** campus networks with your own account. Keep it running to check internet access and retry sign-in after a disconnect. Campus fees, device limits and network policies still apply. A new login may disconnect another device using the same account.

## Install

Expand **Assets** on the [release page](https://github.com/mi179/campusnet-guard/releases/latest). The desktop packages include the runtime. Check the matching SHA-256 file before opening a download. If you cannot verify the source, stop.

| System | File | Next step |
| --- | --- | --- |
| Windows x64 | `campusnet-guard-windows.zip` | Extract all, then launch `1-点我启动-校园网守护.exe`. |
| Mac with an Apple M-series chip | `campusnet-guard-macos-apple-silicon.dmg` | Drag CampusNet Guard into Applications. |
| Intel Mac | `campusnet-guard-macos-intel.dmg` | Drag CampusNet Guard into Applications. |
| Debian or Ubuntu | `campusnet-guard_all.deb` | From the download folder run `sudo apt install ./campusnet-guard_all.deb`, then `campusnet-gui`. |

## Sign in and stay connected

1. Connect to campus Wi-Fi or Ethernet. Check the portal host with campus IT before entering credentials. The default `172.16.54.18` is campus-specific. If it differs and the setup screen has no host field, use the official web login. On Windows you can also run `& '.\9-排障工具-不懂不用点.exe' setup` in PowerShell from the extracted folder. If you installed the CLI, use `campusnet setup`. The Mac DMG supplies the GUI only.
2. The UI is in Chinese. In the **v0.1.7 release**, enter your student ID (学号), password (密码) and the same provider (运营商) as on the official portal. Click **验证并保存** to sign in and save. In the **main branch GUI**, use **高级 → 添加账号 → 保存并验证**. Both initiate a real sign-in.
3. Check an external website. To reconnect on drops, enable **断线后自动重连** or choose **主页 → 开始守护**. In v0.1.7, after setup or a manual launch, if the box already looks checked, clear it and check it again to start monitoring. Minimize the window to keep it running. Disable the checkbox or click **停止守护** to stop retries. **注销** and **注销下线** send a logout request that may affect others on a shared connection.
4. If you are already online and setup cannot obtain login parameters, wait until the portal next asks you to sign in. If the portal rejects the account, check the provider, password and device limit before retrying.

## Troubleshooting and privacy

Check connectivity with **诊断** in v0.1.7 or **检测网络** on main. The CLI offers `campusnet doctor` for routing details. `campusnet test` attempts a real login. A VPN or virtual adapter alone does not prove interference. Only consider a direct rule for your verified portal host if sign-in fails and diagnostics point to routing. The app does not change system DNS, routing or proxy settings.

Settings are per user. The v0.1.7 release uses the folder `campusnet-guard` and this source tree uses `cyber-lobster` under Windows `%APPDATA%`, macOS `~/Library/Application Support/` or Linux `~/.config/` by default. Windows uses DPAPI. macOS and Linux use a local user key (`~/.cyber_lobster_key` on main, `key` in the application data directory for v0.1.7). When moving from v0.1.7 to main, add your account again. Keep configuration files, keys, full portal URLs and test archives private.

[Report an issue](https://github.com/mi179/campusnet-guard/issues) with the OS, download or branch, action, expected result and a redacted message. The [user guide](docs/USER_GUIDE.md) and [diagnostic guide](scripts/livetest/README-先看这个.md) include examples in Chinese. The diagnostic builds were tested on macOS with TUN and Windows without an active TUN detected. Windows TUN behavior remains unverified.

## From source

Use Python 3.10 or newer with Tk installed. In a virtual environment at the repository root run `python -m pip install -e .`, then `campusnet-gui` or `campusnet --help`. For offline tests run `python -m unittest discover -s tests`. Optional shared portal fixtures are skipped when absent. See [maintainer notes](docs/PROJECT_CONTEXT.md), [usage terms](docs/DISCLAIMER.md) and the [MIT license](LICENSE).
