"""Windows 显示缩放。必须在创建 Tk 之前调用。

没有声明 DPI 感知时，Windows 会把窗口当位图拉大，界面发糊。
这里先要 Per-Monitor，再退到系统级，最后才用旧的 SetProcessDPIAware。
"""

from __future__ import annotations

import sys

_E_ACCESSDENIED = 0x80070005


def _HRESULT(value: int) -> int:
    return int(value) & 0xFFFFFFFF


def enable_dpi_awareness() -> str:
    """返回 per-monitor、system、legacy、already、skipped 或 unavailable。"""
    if not sys.platform.startswith("win"):
        return "skipped"
    import ctypes

    try:
        shcore = ctypes.windll.shcore
    except (AttributeError, OSError):
        shcore = None
    set_awareness = getattr(shcore, "SetProcessDpiAwareness", None) if shcore is not None else None
    if set_awareness is not None:
        for level, name in ((2, "per-monitor"), (1, "system")):
            try:
                code = _HRESULT(set_awareness(level))
            except OSError:
                continue
            if code == 0:
                return name
            # 进程已经设过感知时再调用会得到 E_ACCESSDENIED。不能降到更低的级别。
            if code == _E_ACCESSDENIED:
                return "already"
    try:
        aware = ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        return "unavailable"
    return "legacy" if aware else "unavailable"


def scaling_for_dpi(pixels_per_inch: float) -> float:
    """Tk 的 scaling 是每磅多少像素。96 DPI 对应 96/72。"""
    if pixels_per_inch <= 0:
        return 1.0
    return float(pixels_per_inch) / 72.0


def apply_tk_scaling(root: object) -> float:
    try:
        pixels = float(root.winfo_fpixels("1i"))  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError, OSError):
        return 1.0
    scale = scaling_for_dpi(pixels)
    try:
        root.tk.call("tk", "scaling", scale)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass
    return scale
