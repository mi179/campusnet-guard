"""用户数据目录。不依赖凭据或网络模块，避免循环导入。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "campusnet-guard"
LEGACY_APP_DIR_NAME = "cyber-lobster"
CONFIG_FILENAME = "config.json"
LEGACY_HOME_CONFIG_NAME = ".cyber_lobster_config.json"
KEY_FILENAME = "key"
LEGACY_KEY_FILENAME = ".cyber_lobster_key"
ENV_CONFIG_PATH = "CAMPUSNET_GUARD_CONFIG"
LEGACY_ENV_CONFIG_PATH = "CYBER_LOBSTER_CONFIG"


def _named_dir(name: str) -> list[Path]:
    """每个平台上这个目录名可能出现的位置。迁移时全部看一遍。"""
    found: list[Path] = []
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            found.append(Path(base) / name)
    found.append(Path.home() / "Library" / "Application Support" / name)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        found.append(Path(xdg) / name)
    found.append(Path.home() / ".config" / name)
    return found


def app_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".config" / APP_DIR_NAME


def legacy_app_dirs() -> list[Path]:
    dirs = _named_dir(LEGACY_APP_DIR_NAME)
    unique: list[Path] = []
    seen: set[str] = set()
    for path in dirs:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def legacy_home_config() -> Path:
    return Path.home() / LEGACY_HOME_CONFIG_NAME


def legacy_key_paths() -> list[Path]:
    paths = [Path.home() / LEGACY_KEY_FILENAME]
    for directory in legacy_app_dirs():
        paths.append(directory / LEGACY_KEY_FILENAME)
        paths.append(directory / KEY_FILENAME)
    return paths


def atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    """先用 0600 创建临时文件，再替换目标。避免先写成默认权限再 chmod。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    os.replace(temporary, path)
    try:
        path.chmod(mode)
    except OSError:
        pass
