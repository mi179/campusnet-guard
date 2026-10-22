"""浅色和深色界面。用 ttk 的 clam 引擎自己画，不带额外主题包。

sv-ttk 和 ttkbootstrap 都带 Tcl 和图片。Debian 包装的是源码，只依赖
python3-tk，这三端的现有打包放不进这种主题包。
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str
    card: str
    ink: str
    muted: str
    line: str
    field: str
    accent: str
    accent_hover: str
    accent_press: str
    on_accent: str
    online: str
    offline: str
    busy: str
    problem: str

    def tone(self, kind: str) -> str:
        return {
            "online": self.online,
            "offline": self.offline,
            "busy": self.busy,
            "problem": self.problem,
        }.get(kind, self.ink)


LIGHT = Palette(
    name="light",
    bg="#f3f5f8",
    card="#ffffff",
    ink="#172033",
    muted="#5d6b7c",
    line="#e1e7ee",
    field="#f7f9fb",
    accent="#2563eb",
    accent_hover="#1d4ed8",
    accent_press="#1e40af",
    on_accent="#ffffff",
    online="#047857",
    offline="#c2410c",
    busy="#2563eb",
    problem="#b91c1c",
)

DARK = Palette(
    name="dark",
    bg="#0e141b",
    card="#18212b",
    ink="#e7eef6",
    muted="#93a3b5",
    line="#2a3644",
    field="#101820",
    accent="#3b82f6",
    accent_hover="#60a5fa",
    accent_press="#2563eb",
    on_accent="#ffffff",
    online="#34d399",
    offline="#fb923c",
    busy="#60a5fa",
    problem="#f87171",
)


def palette_for(name: str | None) -> Palette:
    if (name or "").lower() == "dark":
        return DARK
    return LIGHT


def appearance_from_windows(apps_use_light_theme: int | None) -> str:
    if apps_use_light_theme == 0:
        return "dark"
    return "light"


def appearance_from_macos(apple_interface_style: str) -> str:
    if "dark" in apple_interface_style.lower():
        return "dark"
    return "light"


def appearance_from_linux(color_scheme: str = "", gtk_theme: str = "", kde_scheme: str = "") -> str:
    """GNOME color-scheme、GTK 主题名或 KDE 方案里出现 dark 就用深色。"""
    text = "\n".join((color_scheme, gtk_theme, kde_scheme)).lower()
    if "prefer-dark" in text or "dark" in text:
        return "dark"
    return "light"


def detect_appearance() -> str:
    if sys.platform == "win32":
        return appearance_from_windows(_windows_apps_use_light_theme())
    if sys.platform == "darwin":
        return appearance_from_macos(_read_defaults("AppleInterfaceStyle"))
    return appearance_from_linux(
        color_scheme=_gsettings("org.gnome.desktop.interface", "color-scheme"),
        gtk_theme=_gtk_theme_name(),
        kde_scheme=_kde_color_scheme(),
    )


def _windows_apps_use_light_theme() -> int | None:
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
    except OSError:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _read_defaults(key: str) -> str:
    return _command(["defaults", "read", "-g", key])


def _gsettings(schema: str, key: str) -> str:
    return _command(["gsettings", "get", schema, key]).strip("'")


def _gtk_theme_name() -> str:
    for relative in (".config/gtk-3.0/settings.ini", ".config/gtk-4.0/settings.ini"):
        path = Path.home() / relative
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if "gtk-theme-name" in line.lower() or "gtk-application-prefer-dark-theme" in line.lower():
                return line
    return ""


def _kde_color_scheme() -> str:
    path = Path.home() / ".config" / "kdeglobals"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        if line.lower().startswith("colorscheme="):
            return line.split("=", 1)[1].strip()
    return ""


def _command(args: list[str]) -> str:
    try:
        completed = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=0.8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()
