"""Per-user startup management for Windows, Linux, and macOS."""

from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


APP_NAME = "CampusNet Guard"
LEGACY_APP_NAME = "CyberLobster"
WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LINUX_AUTOSTART_FILENAME = "campusnet-guard.desktop"
MACOS_LAUNCH_AGENT_LABEL = "blog.journeymind.campusnet-guard"


class StartupError(RuntimeError):
    """Raised when startup settings cannot be changed."""


@dataclass(frozen=True)
class StartupStatus:
    supported: bool
    enabled: bool
    command: str = ""
    location: str = ""
    reason: str = ""


def build_startup_command(mode: str = "gui") -> str:
    """Build the command stored in the OS startup location."""
    mode = (mode or "gui").lower()
    if mode not in {"gui", "cli"}:
        raise ValueError("mode must be 'gui' or 'cli'")

    executable = _current_executable()
    if _is_frozen():
        target = _sibling_executable(executable, mode)
        args = [str(target)]
    else:
        module = "campusnet_guard.gui" if mode == "gui" else "campusnet_guard.cli"
        args = [sys.executable, "-m", module]

    args.append("--autostart" if mode == "gui" else "watch")
    if sys.platform == "win32":
        return subprocess.list2cmdline(args)
    return shlex.join(args)


def get_startup_status() -> StartupStatus:
    if sys.platform.startswith("linux"):
        path = _linux_autostart_path()
        command = _get_linux_autostart_command(path)
        return StartupStatus(
            supported=True,
            enabled=bool(command),
            command=command,
            location=str(path),
        )

    if sys.platform == "darwin":
        path = _macos_launch_agent_path()
        command = _get_macos_startup_command(path)
        return StartupStatus(
            supported=True,
            enabled=bool(command),
            command=command,
            location=str(path),
        )

    if sys.platform != "win32":
        return StartupStatus(
            supported=False,
            enabled=False,
            location="",
            reason="当前系统暂不支持在程序内直接设置开机自启动。",
        )

    try:
        command = _get_windows_run_value()
    except OSError as exc:
        raise StartupError(f"读取开机自启动状态失败: {exc}") from exc

    return StartupStatus(
        supported=True,
        enabled=bool(command),
        command=command,
        location=rf"HKCU\{WINDOWS_RUN_KEY}\{APP_NAME}",
    )


def enable_startup(command: str | None = None, mode: str = "gui") -> StartupStatus:
    startup_command = command or build_startup_command(mode=mode)

    if sys.platform.startswith("linux"):
        path = _linux_autostart_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "\n".join(
                    [
                        "[Desktop Entry]",
                        "Type=Application",
                        "Name=CampusNet Guard",
                        "Name[zh_CN]=校园网守护",
                        f"Exec={startup_command}",
                        "Icon=campusnet-guard",
                        "Terminal=false",
                        "X-GNOME-Autostart-enabled=true",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            path.chmod(0o600)
        except OSError as exc:
            raise StartupError(f"开启开机自启动失败: {exc}") from exc
        return StartupStatus(
            supported=True,
            enabled=True,
            command=startup_command,
            location=str(path),
        )

    if sys.platform == "darwin":
        path = _macos_launch_agent_path()
        try:
            arguments = shlex.split(startup_command)
            if not arguments:
                raise ValueError("启动命令为空")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as stream:
                plistlib.dump(
                    {
                        "Label": MACOS_LAUNCH_AGENT_LABEL,
                        "ProgramArguments": arguments,
                        "RunAtLoad": True,
                        "ProcessType": "Interactive",
                    },
                    stream,
                    sort_keys=False,
                )
            path.chmod(0o600)
        except (OSError, ValueError) as exc:
            raise StartupError(f"开启开机自启动失败: {exc}") from exc
        return StartupStatus(
            supported=True,
            enabled=True,
            command=startup_command,
            location=str(path),
        )

    if sys.platform != "win32":
        raise StartupError("当前系统暂不支持在程序内直接开启开机自启动。")

    try:
        _set_windows_run_value(startup_command)
    except OSError as exc:
        raise StartupError(f"开启开机自启动失败: {exc}") from exc

    return StartupStatus(
        supported=True,
        enabled=True,
        command=startup_command,
        location=rf"HKCU\{WINDOWS_RUN_KEY}\{APP_NAME}",
    )


def disable_startup() -> StartupStatus:
    if sys.platform.startswith("linux"):
        path = _linux_autostart_path()
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise StartupError(f"关闭开机自启动失败: {exc}") from exc
        return StartupStatus(
            supported=True,
            enabled=False,
            command="",
            location=str(path),
        )

    if sys.platform == "darwin":
        path = _macos_launch_agent_path()
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise StartupError(f"关闭开机自启动失败: {exc}") from exc
        return StartupStatus(
            supported=True,
            enabled=False,
            command="",
            location=str(path),
        )

    if sys.platform != "win32":
        raise StartupError("当前系统暂不支持在程序内直接关闭开机自启动。")

    try:
        _delete_windows_run_value()
    except OSError as exc:
        raise StartupError(f"关闭开机自启动失败: {exc}") from exc

    return StartupStatus(
        supported=True,
        enabled=False,
        command="",
        location=rf"HKCU\{WINDOWS_RUN_KEY}\{APP_NAME}",
    )


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _current_executable() -> Path:
    if _is_frozen():
        return Path(sys.executable).resolve()
    return Path(sys.argv[0]).resolve()


def _sibling_executable(current: Path, mode: str) -> Path:
    if sys.platform != "win32":
        return current

    wanted = "campusnet-guard-gui.exe" if mode == "gui" else "campusnet-guard-cli.exe"
    sibling = current.with_name(wanted)
    if sibling.exists():
        return sibling
    return current


def _linux_autostart_path() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME")
    base = Path(config_home).expanduser() if config_home else Path.home() / ".config"
    return base / "autostart" / LINUX_AUTOSTART_FILENAME


def _get_linux_autostart_command(path: Path) -> str:
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise StartupError(f"读取开机自启动状态失败: {exc}") from exc

    hidden = False
    command = ""
    for raw_line in content.splitlines():
        key, separator, value = raw_line.partition("=")
        if not separator:
            continue
        if key.strip().lower() == "hidden":
            hidden = value.strip().lower() == "true"
        elif key.strip().lower() == "exec":
            command = value.strip()
    return "" if hidden else command


def _macos_launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MACOS_LAUNCH_AGENT_LABEL}.plist"


def _get_macos_startup_command(path: Path) -> str:
    try:
        with path.open("rb") as stream:
            data = plistlib.load(stream)
    except FileNotFoundError:
        return ""
    except (OSError, plistlib.InvalidFileException) as exc:
        raise StartupError(f"读取开机自启动状态失败: {exc}") from exc

    arguments = data.get("ProgramArguments", [])
    if data.get("Disabled") or not isinstance(arguments, list):
        return ""
    return shlex.join(str(argument) for argument in arguments)


def _read_run_value(key, name: str) -> str:
    import winreg

    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return ""
    return str(value)


def _get_windows_run_value() -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_READ) as key:
            current = _read_run_value(key, APP_NAME)
            if current:
                return current
            return _read_run_value(key, LEGACY_APP_NAME)
    except FileNotFoundError:
        return ""


def _set_windows_run_value(command: str) -> None:
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
        try:
            winreg.DeleteValue(key, LEGACY_APP_NAME)
        except FileNotFoundError:
            pass


def _delete_windows_run_value() -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for name in (APP_NAME, LEGACY_APP_NAME):
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
    except FileNotFoundError:
        pass
