"""Opt-in, structured evidence for the Mac and Windows live-test launchers."""

from __future__ import annotations

import ipaddress
import json
import socket
import struct
import sys
import threading
from datetime import datetime
from pathlib import Path

_path: Path | None = None
_lock = threading.Lock()
_OPERATIONS = {
    "/eportal/InterFace.do?method=pageInfo": "key",
    "/eportal/InterFace.do?method=login": "login",
    "/eportal/InterFace.do?method=logout": "logout",
}


def enable(directory: Path) -> None:
    global _path
    _path = directory / "app-events.jsonl"
    _write("app_ready")


def _write(kind: str, **fields) -> None:
    if _path is None:
        return
    row = {"t": datetime.now().strftime("%H:%M:%S.%f")[:-3], "kind": kind, **fields}
    # One complete record per write, independent of the monitor's shutdown.
    with _lock, _path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row) + "\n")


def _bound_iface(sock) -> str:
    from cyber_lobster import portal_binding as binding

    v6 = sock.family == socket.AF_INET6
    level = socket.IPPROTO_IPV6 if v6 else socket.IPPROTO_IP
    if sys.platform == "win32":
        option = binding.WINDOWS_IPV6_UNICAST_IF if v6 else binding.WINDOWS_IP_UNICAST_IF
        index, = struct.unpack("=I" if v6 else "!I", sock.getsockopt(level, option, 4))
        return f"#{index}" if index else "-"
    option = binding.MACOS_IPV6_BOUND_IF if v6 else binding.MACOS_IP_BOUND_IF
    index = sock.getsockopt(level, option)
    return socket.if_indextoname(index) if index else "-"


def request_sent(url: str, sock, mode: str) -> None:
    """Observe the socket after sending, including on a reused HTTP connection."""
    if _path is None:
        return
    try:
        operation = _OPERATIONS.get(url)
        if operation is None:
            return
        source = None
        bound = "?"
        try:
            source = str(ipaddress.ip_address(sock.getsockname()[0].split("%")[0]))
        except (OSError, ValueError, AttributeError):
            pass
        try:
            bound = _bound_iface(sock)
        except (OSError, ValueError, AttributeError, struct.error):
            pass
        _write("app_request", op=operation, source=source, bound=bound, mode=mode)
    except Exception:
        # Diagnostics must never turn a sent POST into a retry.
        pass


def login_result(outcome: str, status: int | None = None) -> None:
    if _path is not None:
        try:
            _write("app_result", outcome=outcome, status=status)
        except OSError:
            pass
