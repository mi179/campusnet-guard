"""Campus portal route inspection and physical interface socket binding.

This module is strictly read-only at the OS level: it inspects the current
routing table to detect whether traffic toward the campus portal host would be
captured by a TUN/VPN virtual adapter (such as macOS ``utun*``, Linux ``tun*``,
or Windows Wintun), selects an eligible physical interface when available, and
binds only CampusNet Guard's own authentication sockets via platform
``setsockopt`` calls:

- macOS (``darwin``): ``IPPROTO_IP`` / ``IP_BOUND_IF`` (25), ``IPV6_BOUND_IF`` (125)
- Linux (``linux``): ``SOL_SOCKET`` / ``SO_BINDTODEVICE`` (25)
- Windows (``windows``): ``IPPROTO_IP`` / ``IP_UNICAST_IF`` (31, network byte order),
  ``IPV6_UNICAST_IF`` (31, host byte order)

It never modifies system routes, DNS settings, proxy settings, or VPN adapters.
When binding is unsupported or fails at runtime, requests fall back to normal
system routing and surface a ``DIRECT`` rule hint for the user's proxy client.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import platform as platform_module
import re
import socket
import struct
import subprocess
import sys
import weakref
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

from requests.adapters import DEFAULT_POOLBLOCK, HTTPAdapter
from urllib3 import exceptions as urllib3_exceptions
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.poolmanager import PoolManager
from urllib3.util.connection import allowed_gai_family

from cyber_lobster import portal_trace

logger = logging.getLogger("cyber-lobster.binding")

# Platform socket option constants verified against platform SDK headers:
# - macOS <netinet/in.h>: IP_BOUND_IF = 25, <netinet6/in6.h>: IPV6_BOUND_IF = 125
# - Linux <asm-generic/socket.h>: SO_BINDTODEVICE = 25 (avoid Darwin's 0x1134 when testing on macOS)
# - Windows <ws2ipdef.h>: IP_UNICAST_IF = 31, IPV6_UNICAST_IF = 31
MACOS_IP_BOUND_IF = getattr(socket, "IP_BOUND_IF", 25)
MACOS_IPV6_BOUND_IF = getattr(socket, "IPV6_BOUND_IF", 125)
LINUX_SO_BINDTODEVICE = (
    socket.SO_BINDTODEVICE
    if sys.platform.startswith("linux") and hasattr(socket, "SO_BINDTODEVICE")
    else 25
)
WINDOWS_IP_UNICAST_IF = (
    socket.IP_UNICAST_IF
    if sys.platform == "win32" and hasattr(socket, "IP_UNICAST_IF")
    else 31
)
WINDOWS_IPV6_UNICAST_IF = (
    socket.IPV6_UNICAST_IF
    if sys.platform == "win32" and hasattr(socket, "IPV6_UNICAST_IF")
    else 31
)

LINUX_IFNAMSIZ = 16
FAKE_IP_NETWORK = ipaddress.IPv4Network("198.18.0.0/15")
WINDOWS_TARGET_IP_ENV = "CAMPUSNET_TARGET_IP"

# Fixed PowerShell script with zero string interpolation. The target IP is
# passed exclusively via the CAMPUSNET_TARGET_IP environment variable and
# validated via [System.Net.IPAddress]::Parse before querying NetTCPIP/NetAdapter.
_WINDOWS_ROUTE_PS_SCRIPT = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "$rawIp = $env:CAMPUSNET_TARGET_IP; "
    "$parsedIp = [System.Net.IPAddress]::Parse($rawIp); "
    "$ip = $parsedIp.IPAddressToString; "
    "$family = if ($parsedIp.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6) "
    "{ 'IPv6' } else { 'IPv4' }; "
    "$best = @(Find-NetRoute -RemoteIPAddress $ip -ErrorAction SilentlyContinue "
    "| Where-Object { $_.DestinationPrefix } "
    "| Select-Object InterfaceIndex,InterfaceAlias,DestinationPrefix,NextHop,RouteMetric,InterfaceMetric); "
    "$routes = @(Get-NetRoute -AddressFamily $family -ErrorAction SilentlyContinue "
    "| Where-Object { $_.DestinationPrefix } "
    "| Select-Object InterfaceIndex,InterfaceAlias,DestinationPrefix,NextHop,RouteMetric,InterfaceMetric); "
    "$adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue "
    "| Select-Object InterfaceIndex,Name,InterfaceDescription,Status,Virtual); "
    "$physical = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue "
    "| ForEach-Object { $_.InterfaceIndex }); "
    "[pscustomobject]@{ Best = $best; Routes = $routes; Adapters = $adapters; PhysicalIndices = $physical } "
    "| ConvertTo-Json -Compress -Depth 4"
)

_SAFE_IP_LITERAL_RE = re.compile(r"^[0-9A-Fa-f:.]+$")
_HOSTNAME_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")

_TUN_DEVICE_PREFIX_RE = re.compile(
    r"^(?:utun|tun|tap|wg|ppp|ipsec|zt)[0-9A-Za-z_.-]*$",
    re.IGNORECASE,
)

_TUN_KEYWORDS = (
    "wintun",
    "utun",
    "wireguard",
    "openvpn",
    "tailscale",
    "zerotier",
    "clash",
    "mihomo",
    "sing-box",
    "singbox",
    "xray",
    "v2ray",
    "shadowrocket",
    "surge",
    "quantumult",
    "nekoray",
    "warp",
    "cloudflare",
    "tap-windows",
    "userspace tunnel",
    "vpn",
    "nordlynx",
    "mullvad",
    "proton",
)

_TUN_TOKEN_RE = re.compile(r"(?:^|[\s_\-/()])(?:tun|tap|tunnel)(?:$|[\s_\-/)0-9])", re.IGNORECASE)

_LOOPBACK_RE = re.compile(r"^(?:lo|lo\d+|loopback.*)$", re.IGNORECASE)

_AUX_VIRTUAL_PREFIX_RE = re.compile(
    r"^(?:gif|stf|awdl|llw|anpi|pktap|bridge|vmenet|xhc|docker|br-|virbr|veth|vmnet|vboxnet|cni|flannel|cali|podman)\d*",
    re.IGNORECASE,
)

_AUX_VIRTUAL_KEYWORDS = (
    "vmware",
    "virtualbox",
    "hyper-v",
    "vethernet",
    "loopback",
    "teredo",
    "isatap",
    "npcap",
    "wsl",
)

RunnerFn = Callable[..., str]
ResolverFn = Callable[[str], Sequence[str] | str]
NameToIndexFn = Callable[[str], int]
SetsockoptFn = Callable[[Any, int, int, bytes | int], Any]
SocketFactoryFn = Callable[..., Any]
GetAddrInfoFn = Callable[..., list[tuple[Any, ...]]]


@dataclass(frozen=True)
class PortalRouteInspection:
    """Read-only routing diagnosis and binding target for a portal host/IP."""

    host: str
    hostname: str = ""
    target_ip: str = ""
    system_name: str = ""
    route_interface: str = ""
    route_interface_index: int | None = None
    route_interface_description: str = ""
    route_is_tun: bool = False
    fake_ip_detected: bool = False
    bind_interface: str = ""
    bind_interface_index: int | None = None
    bind_supported: bool = False
    fallback_reason: str = ""
    direct_rule_hint: str = ""


@dataclass(frozen=True)
class PortalBindingDiagnosis:
    """Combined route inspection and dry-run socket option probe for doctor/GUI."""

    inspection: PortalRouteInspection
    probe_attempted: bool = False
    bind_ready: bool = False
    probe_error: str = ""

    @property
    def needs_direct_rule_hint(self) -> bool:
        ins = self.inspection
        if ins.route_is_tun or ins.fake_ip_detected:
            return True
        if ins.fallback_reason or self.probe_error:
            return True
        return False


@dataclass
class PortalBindRuntimeState:
    """Mutable per-session state tracking runtime socket bind outcomes."""

    inspection: PortalRouteInspection | None = None
    inspections_by_ip: dict[str, PortalRouteInspection] = field(default_factory=dict)
    disabled_targets: set[str] = field(default_factory=set)
    bound_succeeded: bool = False
    fell_back: bool = False
    fallback_error: str = ""
    fallback_hint: str = ""
    _warned_reasons: set[str] = field(default_factory=set)

    def record_fallback(self, reason: str, direct_rule_hint: str = "") -> None:
        self.fell_back = True
        if reason:
            self.fallback_error = reason
        if direct_rule_hint:
            self.fallback_hint = direct_rule_hint
        key = f"{reason}|{direct_rule_hint}"
        if key not in self._warned_reasons:
            self._warned_reasons.add(key)
            hint = f"；建议在代理软件添加直连规则: {direct_rule_hint}" if direct_rule_hint else ""
            logger.warning("%s%s", reason, hint)


def normalize_system_name(system_name: str | None = None) -> str:
    raw = (system_name or platform_module.system()).strip().lower()
    if raw in ("win32", "cygwin", "msys"):
        return "windows"
    if raw.startswith("linux"):
        return "linux"
    if raw == "macos":
        return "darwin"
    return raw


def _parse_unscoped_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Parse an IPv4/IPv6 literal, explicitly rejecting IPv6 zone/scope IDs."""
    text = (value or "").strip()
    if not text or "%" in text:
        raise ValueError("scoped or empty IP address is not supported")
    ip_obj = ipaddress.ip_address(text)
    if getattr(ip_obj, "scope_id", None) is not None:
        raise ValueError("scoped IPv6 address is not supported")
    canonical = str(ip_obj)
    if not _SAFE_IP_LITERAL_RE.fullmatch(canonical):
        raise ValueError("unexpected characters in IP literal")
    return ip_obj


def _is_valid_dns_hostname(hostname: str) -> bool:
    if not hostname or len(hostname) > 253:
        return False
    trimmed = hostname[:-1] if hostname.endswith(".") else hostname
    if not trimmed:
        return False
    labels = trimmed.split(".")
    if all(label.isdigit() for label in labels):
        return False
    return all(_HOSTNAME_LABEL_RE.fullmatch(label) is not None for label in labels)


def parse_portal_authority(host: str) -> tuple[str, int | None]:
    """Parse a portal ``host`` setting into ``(hostname_or_ip, port_or_none)``.

    Supports bare IPv4 (``172.16.54.18``), IPv4:port (``172.16.54.18:801``),
    bare IPv6 (``2001:db8::18``), bracketed IPv6 with optional port
    (``[2001:db8::18]:8080``), DNS hostnames, and ``http(s)://host[:port]``.
    Explicitly rejects scoped IPv6 (``%zone``), userinfo (``@``), paths,
    whitespace/control characters, and out-of-range ports.
    """
    raw = (host or "").strip()
    if not raw or re.search(r"[\s\x00-\x1f\x7f]", raw):
        raise ValueError("认证服务器地址为空或包含非法字符")
    if "%" in raw:
        raise ValueError("暂不支持带作用域（%zone）的 IPv6 认证服务器地址")

    if "://" in raw:
        parsed = urlsplit(raw)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("认证服务器协议仅支持 http 或 https")
        if parsed.username or parsed.password or "@" in parsed.netloc:
            raise ValueError("认证服务器地址不允许包含用户信息")
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError("认证服务器地址不应包含路径或查询参数")
        authority = parsed.netloc
    else:
        if any(ch in raw for ch in ("/", "?", "#", "@")):
            raise ValueError("认证服务器地址格式无效")
        # Handle bare IPv4 / bare IPv6 before urlsplit("//...") so unbracketed
        # IPv6 literals like "2001:db8::18" are never truncated at the first ':'.
        if not raw.startswith("[") and "]" not in raw:
            try:
                ip_obj = _parse_unscoped_ip(raw)
                return (str(ip_obj), None)
            except ValueError:
                if raw.count(":") > 1:
                    raise ValueError("IPv6 认证服务器带端口时需使用方括号，如 [2001:db8::1]:8080")
        authority = raw

    if not authority:
        raise ValueError("认证服务器地址无效")
    if authority.endswith(":"):
        raise ValueError("认证服务器端口不能为空")

    parsed_auth = urlsplit(f"//{authority}")
    if (
        parsed_auth.username
        or parsed_auth.password
        or parsed_auth.path
        or parsed_auth.query
        or parsed_auth.fragment
    ):
        raise ValueError("认证服务器地址格式无效")

    try:
        port = parsed_auth.port
    except ValueError as exc:
        raise ValueError("认证服务器端口无效") from exc

    if port is not None and not (1 <= port <= 65535):
        raise ValueError("认证服务器端口超出范围")

    hostname = (parsed_auth.hostname or "").strip()
    if not hostname:
        raise ValueError("认证服务器主机名为空")

    if authority.startswith("["):
        try:
            ip_obj = _parse_unscoped_ip(hostname)
        except ValueError as exc:
            raise ValueError("方括号内必须是无作用域的 IPv6 地址") from exc
        if not isinstance(ip_obj, ipaddress.IPv6Address):
            raise ValueError("方括号仅用于 IPv6 地址")
        return (str(ip_obj), port)

    try:
        ip_obj = _parse_unscoped_ip(hostname)
        return (str(ip_obj), port)
    except ValueError:
        pass

    if not _is_valid_dns_hostname(hostname):
        raise ValueError("认证服务器主机名或 IP 地址无效")
    return (hostname, port)


def extract_portal_hostname(host: str) -> str:
    try:
        hostname, _port = parse_portal_authority(host)
        return hostname
    except ValueError:
        return ""


def format_portal_url_host(host: str) -> str:
    """Format ``host`` safely for ``http://<authority>/...`` URLs (brackets bare IPv6)."""
    try:
        hostname, port = parse_portal_authority(host)
    except ValueError:
        return (host or "").strip()
    if ":" in hostname:
        return f"[{hostname}]:{port}" if port is not None else f"[{hostname}]"
    return f"{hostname}:{port}" if port is not None else hostname


def format_direct_rule_hint(host: str) -> str:
    hostname = extract_portal_hostname(host)
    if not hostname:
        return ""
    try:
        ip_obj = _parse_unscoped_ip(hostname)
    except ValueError:
        return f"DOMAIN,{hostname},DIRECT"
    if isinstance(ip_obj, ipaddress.IPv6Address):
        return f"IP-CIDR6,{ip_obj}/128,DIRECT,no-resolve"
    return f"IP-CIDR,{ip_obj}/32,DIRECT,no-resolve"


def is_loopback_interface(name: str, description: str = "") -> bool:
    clean_name = (name or "").strip()
    clean_desc = (description or "").strip().lower()
    if _LOOPBACK_RE.fullmatch(clean_name):
        return True
    return "loopback" in clean_desc


def is_tun_interface(name: str, description: str = "") -> bool:
    """Return True if an interface name/description looks like a TUN/VPN adapter."""
    clean_name = (name or "").strip()
    combined = f"{clean_name} {description or ''}".strip().lower()
    if not combined:
        return False
    if _TUN_DEVICE_PREFIX_RE.fullmatch(clean_name):
        return True
    if any(keyword in combined for keyword in _TUN_KEYWORDS):
        return True
    return bool(_TUN_TOKEN_RE.search(combined))


def is_physical_candidate_interface(name: str, description: str = "") -> bool:
    """Return True if the interface is suitable as a campus LAN physical egress."""
    clean_name = (name or "").strip()
    if not clean_name:
        return False
    if is_loopback_interface(clean_name, description):
        return False
    if is_tun_interface(clean_name, description):
        return False
    if _AUX_VIRTUAL_PREFIX_RE.match(clean_name):
        return False
    combined = f"{clean_name} {description or ''}".lower()
    if any(word in combined for word in _AUX_VIRTUAL_KEYWORDS):
        return False
    # macOS ap1 (Wi-Fi AP / Continuity) is not the station interface
    if re.fullmatch(r"ap\d+", clean_name, re.IGNORECASE):
        return False
    return True


def _default_runner(
    command: Sequence[str],
    env: Mapping[str, str] | None = None,
) -> str:
    merged_env = None
    if env:
        merged_env = os.environ.copy()
        merged_env.update(env)
    completed = subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=3,
        check=False,
        env=merged_env,
    )
    return completed.stdout or ""


def _invoke_runner(
    runner: RunnerFn,
    command: Sequence[str],
    env: Mapping[str, str] | None = None,
) -> str:
    if env:
        try:
            return runner(command, env=env)
        except TypeError:
            return runner(command)
    return runner(command)


def _default_resolver(hostname: str) -> list[str]:
    infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    results: list[str] = []
    for family, _socktype, _proto, _canon, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        addr = str(sockaddr[0])
        if "%" in addr:
            continue
        try:
            canonical = str(_parse_unscoped_ip(addr))
        except ValueError:
            continue
        if canonical not in results:
            results.append(canonical)
    if results:
        return results
    raise socket.gaierror(f"no unscoped address resolved for {hostname}")


def _normalize_resolved_ips(resolved: Sequence[str] | str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    raw_items = [resolved] if isinstance(resolved, str) else list(resolved)
    parsed: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for item in raw_items:
        ip_obj = _parse_unscoped_ip(str(item))
        if ip_obj not in parsed:
            parsed.append(ip_obj)
    if not parsed:
        raise ValueError("未解析到任何有效 IP 地址")
    return parsed


def _default_nametoindex(ifname: str) -> int:
    fn = getattr(socket, "if_nametoindex", None)
    if fn is None:
        raise OSError("socket.if_nametoindex unavailable")
    return int(fn(ifname))


def _default_setsockopt(sock: Any, level: int, optname: int, value: bytes | int) -> Any:
    return sock.setsockopt(level, optname, value)


def _parse_bsd_destination(
    token: str,
    is_ipv6: bool,
) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    """Parse macOS/BSD netstat destination tokens such as ``default``, ``172.16/12``, ``0/1``."""
    raw = (token or "").strip()
    if not raw:
        return None
    if raw == "default":
        return ipaddress.IPv6Network("::/0") if is_ipv6 else ipaddress.IPv4Network("0.0.0.0/0")

    if is_ipv6:
        cleaned = re.sub(r"%[^/]+", "", raw)
        try:
            if "/" in cleaned:
                return ipaddress.IPv6Network(cleaned, strict=False)
            return ipaddress.IPv6Network(f"{cleaned}/128", strict=False)
        except ValueError:
            return None

    if ":" in raw or "#" in raw:
        return None

    addr_part, sep, prefix_part = raw.partition("/")
    parts = addr_part.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    if not all(part.isdigit() and 0 <= int(part) <= 255 for part in parts):
        return None
    padded = ".".join(parts + ["0"] * (4 - len(parts)))
    if sep:
        if not prefix_part.isdigit():
            return None
        prefix = int(prefix_part)
    else:
        prefix = 8 * len(parts)
    try:
        return ipaddress.IPv4Network(f"{padded}/{prefix}", strict=False)
    except ValueError:
        return None


def _select_darwin_physical_from_netstat(
    netstat_output: str,
    target_ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> str:
    is_ipv6 = isinstance(target_ip_obj, ipaddress.IPv6Address)
    flags_col = 2
    netif_col = 3
    candidates: list[tuple[int, int, int, str]] = []

    for idx, raw_line in enumerate(netstat_output.splitlines()):
        line = raw_line.strip()
        if not line:
            continue
        cols = line.split()
        if cols[0] == "Destination" and "Netif" in cols:
            if "Flags" in cols:
                flags_col = cols.index("Flags")
            netif_col = cols.index("Netif")
            continue
        if len(cols) <= max(flags_col, netif_col):
            continue

        dest_net = _parse_bsd_destination(cols[0], is_ipv6=is_ipv6)
        if dest_net is None or target_ip_obj not in dest_net:
            continue

        flags = cols[flags_col]
        if "U" not in flags or "B" in flags or "R" in flags:
            continue

        ifname = cols[netif_col]
        if not is_physical_candidate_interface(ifname):
            continue

        unscoped_rank = 0 if "I" in flags else 1
        candidates.append((dest_net.prefixlen, unscoped_rank, -idx, ifname))

    if not candidates:
        return ""
    candidates.sort(reverse=True)
    return candidates[0][3]


def _inspect_darwin_route(
    target_ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    runner: RunnerFn,
    nametoindex: NameToIndexFn,
    base: dict[str, Any],
) -> PortalRouteInspection:
    is_ipv6 = isinstance(target_ip_obj, ipaddress.IPv6Address)
    cmd = ["route", "-n", "get"]
    if is_ipv6:
        cmd.append("-inet6")
    cmd.append(str(target_ip_obj))

    route_if = ""
    try:
        route_out = _invoke_runner(runner, cmd)
        match = re.search(r"^\s*interface:\s*(\S+)", route_out, re.MULTILINE)
        if match:
            route_if = match.group(1).strip()
    except (OSError, subprocess.SubprocessError, TimeoutError):
        route_if = ""

    route_is_tun = is_tun_interface(route_if) if route_if else False
    bind_if = ""

    if route_if and not route_is_tun and is_physical_candidate_interface(route_if):
        bind_if = route_if
    else:
        try:
            netstat_cmd = ["netstat", "-rn", "-f", "inet6" if is_ipv6 else "inet"]
            netstat_out = _invoke_runner(runner, netstat_cmd)
            bind_if = _select_darwin_physical_from_netstat(netstat_out, target_ip_obj)
        except (OSError, subprocess.SubprocessError, TimeoutError):
            bind_if = ""

    if not route_if and not bind_if:
        return PortalRouteInspection(
            **base,
            fallback_reason="无法查询 macOS 路由出口接口",
        )

    if base.get("fake_ip_detected"):
        return PortalRouteInspection(
            **base,
            route_interface=route_if,
            route_is_tun=route_is_tun or True,
            bind_interface=bind_if,
            bind_supported=False,
            fallback_reason="认证服务器域名解析结果含代理 Fake-IP（198.18.0.0/15），绑定物理网卡无法直达真实服务器",
        )

    if not bind_if:
        reason = (
            f"当前路由经由虚拟网卡 {route_if}，且未在路由表中找到可用物理网卡"
            if route_is_tun
            else f"出口网卡 {route_if} 不是可绑定的物理网卡"
        )
        return PortalRouteInspection(
            **base,
            route_interface=route_if,
            route_is_tun=route_is_tun,
            bind_supported=False,
            fallback_reason=reason,
        )

    try:
        if_index = int(nametoindex(bind_if))
        if if_index <= 0:
            raise OSError(f"invalid interface index {if_index}")
    except OSError as exc:
        return PortalRouteInspection(
            **base,
            route_interface=route_if,
            route_is_tun=route_is_tun,
            bind_interface=bind_if,
            bind_supported=False,
            fallback_reason=f"无法读取物理网卡 {bind_if} 的系统索引: {exc}",
        )

    return PortalRouteInspection(
        **base,
        route_interface=route_if or bind_if,
        route_is_tun=route_is_tun,
        bind_interface=bind_if,
        bind_interface_index=if_index,
        bind_supported=True,
    )


_LINUX_SKIP_ROUTE_TYPES = {
    "local",
    "broadcast",
    "multicast",
    "unreachable",
    "blackhole",
    "prohibit",
    "throw",
    "anycast",
}


def _parse_linux_prefix(
    token: str,
    is_ipv6: bool,
) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    if token == "default":
        return ipaddress.IPv6Network("::/0") if is_ipv6 else ipaddress.IPv4Network("0.0.0.0/0")
    try:
        net = ipaddress.ip_network(token, strict=False)
    except ValueError:
        return None
    if is_ipv6 and isinstance(net, ipaddress.IPv6Network):
        return net
    if not is_ipv6 and isinstance(net, ipaddress.IPv4Network):
        return net
    return None


def _select_linux_physical_from_routes(
    routes_output: str,
    target_ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> str:
    is_ipv6 = isinstance(target_ip_obj, ipaddress.IPv6Address)
    candidates: list[tuple[int, int, int, str]] = []

    for idx, raw_line in enumerate(routes_output.splitlines()):
        line = raw_line.replace("\\", " ").strip()
        if not line:
            continue
        tokens = line.split()
        if not tokens or tokens[0] in _LINUX_SKIP_ROUTE_TYPES:
            continue
        dest_token = tokens[1] if tokens[0] == "unicast" and len(tokens) > 1 else tokens[0]
        dest_net = _parse_linux_prefix(dest_token, is_ipv6=is_ipv6)
        if dest_net is None or target_ip_obj not in dest_net:
            continue

        dev_match = re.search(r"\bdev\s+(\S+)", line)
        if not dev_match:
            continue
        ifname = dev_match.group(1).strip()
        if not is_physical_candidate_interface(ifname):
            continue

        metric_match = re.search(r"\bmetric\s+(\d+)", line)
        metric = int(metric_match.group(1)) if metric_match else 0
        candidates.append((-dest_net.prefixlen, metric, idx, ifname))

    if not candidates:
        return ""
    candidates.sort()
    return candidates[0][3]


def _inspect_linux_route(
    target_ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    runner: RunnerFn,
    base: dict[str, Any],
) -> PortalRouteInspection:
    is_ipv6 = isinstance(target_ip_obj, ipaddress.IPv6Address)
    prefix = ["ip", "-6", "-o"] if is_ipv6 else ["ip", "-o"]

    route_if = ""
    try:
        out = _invoke_runner(runner, [*prefix, "route", "get", str(target_ip_obj)])
        first_line = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
        first_word = first_line.split()[0] if first_line else ""
        if first_word not in _LINUX_SKIP_ROUTE_TYPES:
            match = re.search(r"\bdev\s+(\S+)", first_line)
            if match:
                route_if = match.group(1).strip()
    except (OSError, subprocess.SubprocessError, TimeoutError):
        route_if = ""

    route_is_tun = is_tun_interface(route_if) if route_if else False
    bind_if = ""

    if route_if and not route_is_tun and is_physical_candidate_interface(route_if):
        bind_if = route_if
    else:
        try:
            table_out = _invoke_runner(runner, [*prefix, "route", "show"])
            bind_if = _select_linux_physical_from_routes(table_out, target_ip_obj)
        except (OSError, subprocess.SubprocessError, TimeoutError):
            bind_if = ""

    if not route_if and not bind_if:
        return PortalRouteInspection(
            **base,
            fallback_reason="无法查询 Linux 路由出口接口",
        )

    if base.get("fake_ip_detected"):
        return PortalRouteInspection(
            **base,
            route_interface=route_if,
            route_is_tun=route_is_tun or True,
            bind_interface=bind_if,
            bind_supported=False,
            fallback_reason="认证服务器域名解析结果含代理 Fake-IP（198.18.0.0/15），绑定物理网卡无法直达真实服务器",
        )

    if not bind_if:
        reason = (
            f"当前路由经由虚拟网卡 {route_if}，且未在主路由表中找到可用物理网卡"
            if route_is_tun
            else f"出口网卡 {route_if} 不是可绑定的物理网卡"
        )
        return PortalRouteInspection(
            **base,
            route_interface=route_if,
            route_is_tun=route_is_tun,
            bind_supported=False,
            fallback_reason=reason,
        )

    if len(bind_if.encode("utf-8")) >= LINUX_IFNAMSIZ:
        return PortalRouteInspection(
            **base,
            route_interface=route_if or bind_if,
            route_is_tun=route_is_tun,
            bind_interface=bind_if,
            bind_supported=False,
            fallback_reason=f"网卡名称 {bind_if} 超过 Linux IFNAMSIZ 限制",
        )

    return PortalRouteInspection(
        **base,
        route_interface=route_if or bind_if,
        route_is_tun=route_is_tun,
        bind_interface=bind_if,
        bind_supported=True,
    )


def _build_windows_route_ps_command(
    target_ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> tuple[list[str], dict[str, str]]:
    canonical_ip = str(_parse_unscoped_ip(str(target_ip_obj)))
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_ROUTE_PS_SCRIPT]
    return (cmd, {WINDOWS_TARGET_IP_ENV: canonical_ip})


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        return [value]
    return []


def _as_int_set(value: Any) -> set[int] | None:
    if value is None:
        return None
    raw_items = value if isinstance(value, list) else [value]
    result: set[int] = set()
    for item in raw_items:
        if isinstance(item, bool):
            continue
        try:
            result.add(int(item))
        except (TypeError, ValueError):
            continue
    return result


def _windows_adapter_is_up(status: Any) -> bool:
    if status is None:
        return False
    text = str(status).strip().lower()
    return text in ("up", "connected", "2")


def _windows_adapter_is_eligible_physical(
    if_idx: int | None,
    adapters_by_index: Mapping[int, Mapping[str, Any]],
    physical_indices: set[int] | None,
) -> tuple[bool, str]:
    """Shared Windows physical-adapter eligibility check for Best and Routes.

    Requires complete adapter metadata: the adapter record must exist, have an
    explicit active ``Status`` (Up/Connected), have an explicit ``Virtual=False``
    property, AND belong to ``Get-NetAdapter -Physical`` (``physical_indices``).
    """
    if not if_idx or if_idx <= 1:
        return (False, "")
    if physical_indices is None or if_idx not in physical_indices:
        return (False, "")

    adapter = adapters_by_index.get(if_idx)
    if not adapter:
        return (False, "")

    if not _windows_adapter_is_up(adapter.get("Status")):
        return (False, "")

    if "Virtual" not in adapter or adapter.get("Virtual") is None:
        return (False, "")
    virtual_flag = adapter.get("Virtual")
    if isinstance(virtual_flag, str):
        if virtual_flag.strip().lower() not in ("false", "0", "no"):
            return (False, "")
    elif isinstance(virtual_flag, bool):
        if virtual_flag:
            return (False, "")
    else:
        return (False, "")

    alias = str(adapter.get("Name") or "").strip()
    desc = str(adapter.get("InterfaceDescription") or "").strip()
    if not alias or not is_physical_candidate_interface(alias, desc):
        return (False, "")
    return (True, alias)


def _inspect_windows_route(
    target_ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    runner: RunnerFn,
    base: dict[str, Any],
) -> PortalRouteInspection:
    is_ipv6 = isinstance(target_ip_obj, ipaddress.IPv6Address)
    cmd, extra_env = _build_windows_route_ps_command(target_ip_obj)
    try:
        raw_out = _invoke_runner(runner, cmd, env=extra_env).strip()
    except (OSError, subprocess.SubprocessError, TimeoutError):
        raw_out = ""

    if not raw_out:
        return PortalRouteInspection(
            **base,
            fallback_reason="无法查询 Windows 路由出口接口",
        )

    try:
        payload = json.loads(raw_out.lstrip("\ufeff"))
    except ValueError:
        return PortalRouteInspection(
            **base,
            fallback_reason="无法解析 Windows 路由查询结果",
        )

    if not isinstance(payload, dict):
        return PortalRouteInspection(
            **base,
            fallback_reason="Windows 路由查询结果格式无效",
        )

    adapters_by_index: dict[int, dict[str, Any]] = {}
    for item in _as_dict_list(payload.get("Adapters")):
        try:
            idx = int(item["InterfaceIndex"])
        except (KeyError, TypeError, ValueError):
            continue
        adapters_by_index[idx] = item

    physical_indices = _as_int_set(payload.get("PhysicalIndices"))

    route_if = ""
    route_if_idx: int | None = None
    route_if_desc = ""
    route_adapter_virtual = False
    best_items = _as_dict_list(payload.get("Best"))
    if best_items:
        best = best_items[0]
        try:
            route_if_idx = int(best["InterfaceIndex"])
        except (KeyError, TypeError, ValueError):
            route_if_idx = None
        adapter = adapters_by_index.get(route_if_idx or -1, {})
        route_if = str(best.get("InterfaceAlias") or adapter.get("Name") or "").strip()
        route_if_desc = str(adapter.get("InterfaceDescription") or "").strip()
        route_adapter_virtual = adapter.get("Virtual") is True or (
            isinstance(adapter.get("Virtual"), str)
            and str(adapter.get("Virtual")).strip().lower() == "true"
        )

    route_is_tun = (
        is_tun_interface(route_if, route_if_desc)
        if (route_if or route_if_desc)
        else False
    )

    bind_if = ""
    bind_if_idx: int | None = None
    best_ok, best_alias = _windows_adapter_is_eligible_physical(
        route_if_idx,
        adapters_by_index,
        physical_indices,
    )
    if best_ok and not route_is_tun:
        bind_if = route_if or best_alias
        bind_if_idx = route_if_idx
    else:
        candidates: list[tuple[int, int, int, str, int]] = []
        for order, item in enumerate(_as_dict_list(payload.get("Routes"))):
            try:
                if_idx = int(item["InterfaceIndex"])
            except (KeyError, TypeError, ValueError):
                continue

            eligible, adapter_name = _windows_adapter_is_eligible_physical(
                if_idx,
                adapters_by_index,
                physical_indices,
            )
            if not eligible:
                continue

            prefix_str = str(item.get("DestinationPrefix") or "").strip()
            try:
                net = ipaddress.ip_network(prefix_str, strict=False)
            except ValueError:
                continue
            if is_ipv6 != isinstance(net, ipaddress.IPv6Network):
                continue
            if net.is_multicast or net.is_loopback:
                continue
            if not is_ipv6 and net == ipaddress.IPv4Network("255.255.255.255/32"):
                continue
            if target_ip_obj not in net:
                continue

            alias = str(item.get("InterfaceAlias") or adapter_name).strip()
            try:
                metric = int(item.get("RouteMetric") or 0) + int(item.get("InterfaceMetric") or 0)
            except (TypeError, ValueError):
                metric = 9999
            candidates.append((-net.prefixlen, metric, order, alias, if_idx))

        if candidates:
            candidates.sort()
            bind_if = candidates[0][3]
            bind_if_idx = candidates[0][4]

    if route_if_idx is None and bind_if_idx is None:
        return PortalRouteInspection(
            **base,
            fallback_reason="未从 Windows 路由表获取到有效出口网卡",
        )

    if base.get("fake_ip_detected"):
        return PortalRouteInspection(
            **base,
            route_interface=route_if,
            route_interface_index=route_if_idx,
            route_interface_description=route_if_desc,
            route_is_tun=route_is_tun or True,
            bind_interface=bind_if,
            bind_interface_index=bind_if_idx,
            bind_supported=False,
            fallback_reason="认证服务器域名解析结果含代理 Fake-IP（198.18.0.0/15），绑定物理网卡无法直达真实服务器",
        )

    if not bind_if_idx or bind_if_idx <= 0:
        label = route_if or route_if_desc or f"ifIndex={route_if_idx}"
        if route_is_tun or route_adapter_virtual:
            reason = f"当前路由经由虚拟网卡 {label}，且未在路由表中找到可用物理网卡"
        else:
            reason = f"出口网卡 {label} 状态不可用或缺少物理网卡元数据"
        return PortalRouteInspection(
            **base,
            route_interface=route_if,
            route_interface_index=route_if_idx,
            route_interface_description=route_if_desc,
            route_is_tun=route_is_tun,
            bind_supported=False,
            fallback_reason=reason,
        )

    return PortalRouteInspection(
        **base,
        route_interface=route_if or bind_if,
        route_interface_index=route_if_idx or bind_if_idx,
        route_interface_description=route_if_desc,
        route_is_tun=route_is_tun,
        bind_interface=bind_if,
        bind_interface_index=bind_if_idx,
        bind_supported=True,
    )


def inspect_portal_route(
    host: str,
    *,
    resolved_ip: str = "",
    system_name: str | None = None,
    runner: RunnerFn | None = None,
    resolver: ResolverFn | None = None,
    nametoindex: NameToIndexFn | None = None,
) -> PortalRouteInspection:
    """Inspect route to ``host`` (or a specific ``resolved_ip``) and pick a physical NIC."""
    system = normalize_system_name(system_name)
    run = _default_runner if runner is None else runner
    resolve = _default_resolver if resolver is None else resolver
    to_index = _default_nametoindex if nametoindex is None else nametoindex

    try:
        hostname, _port = parse_portal_authority(host)
    except ValueError as exc:
        return PortalRouteInspection(
            host=host,
            system_name=system,
            fallback_reason=str(exc),
        )

    direct_rule = format_direct_rule_hint(host)
    is_domain = False
    try:
        literal_ip = _parse_unscoped_ip(hostname)
    except ValueError:
        literal_ip = None
        is_domain = True

    fake_ip = False
    if resolved_ip:
        try:
            ip_obj = _parse_unscoped_ip(resolved_ip)
        except ValueError as exc:
            return PortalRouteInspection(
                host=host,
                hostname=hostname,
                system_name=system,
                fallback_reason=f"解析到的目标地址不受支持: {exc}",
                direct_rule_hint=direct_rule,
            )
        fake_ip = bool(
            is_domain
            and isinstance(ip_obj, ipaddress.IPv4Address)
            and ip_obj in FAKE_IP_NETWORK
        )
    elif literal_ip is not None:
        ip_obj = literal_ip
    else:
        try:
            ip_candidates = _normalize_resolved_ips(resolve(hostname))
        except (OSError, ValueError) as exc:
            return PortalRouteInspection(
                host=host,
                hostname=hostname,
                system_name=system,
                fallback_reason=f"无法解析认证服务器地址: {exc}",
                direct_rule_hint=direct_rule,
            )
        fake_ip = any(
            isinstance(candidate, ipaddress.IPv4Address) and candidate in FAKE_IP_NETWORK
            for candidate in ip_candidates
        )
        ip_obj = ip_candidates[0]

    base = {
        "host": host,
        "hostname": hostname,
        "target_ip": str(ip_obj),
        "system_name": system,
        "fake_ip_detected": fake_ip,
        "direct_rule_hint": direct_rule,
    }

    if system == "darwin":
        return _inspect_darwin_route(ip_obj, run, to_index, base)
    if system == "linux":
        return _inspect_linux_route(ip_obj, run, base)
    if system == "windows":
        return _inspect_windows_route(ip_obj, run, base)

    return PortalRouteInspection(
        **base,
        fallback_reason=f"当前平台 {system} 暂不支持认证网卡绑定",
    )


def build_socket_bind_option(
    inspection: PortalRouteInspection,
    address_family: int = socket.AF_INET,
) -> tuple[int, int, bytes | int]:
    """Build the ``(level, optname, optval)`` tuple for ``setsockopt``."""
    if not inspection.bind_supported:
        raise OSError(inspection.fallback_reason or "physical interface binding unavailable")

    system = inspection.system_name
    is_ipv6 = address_family == socket.AF_INET6

    if system == "darwin":
        if not inspection.bind_interface_index or inspection.bind_interface_index <= 0:
            raise OSError("missing macOS interface index")
        if is_ipv6:
            return (socket.IPPROTO_IPV6, MACOS_IPV6_BOUND_IF, int(inspection.bind_interface_index))
        return (socket.IPPROTO_IP, MACOS_IP_BOUND_IF, int(inspection.bind_interface_index))

    if system == "linux":
        if not inspection.bind_interface:
            raise OSError("missing Linux interface name")
        encoded = inspection.bind_interface.encode("utf-8")
        if len(encoded) >= LINUX_IFNAMSIZ:
            raise OSError(f"interface name too long: {inspection.bind_interface}")
        return (socket.SOL_SOCKET, LINUX_SO_BINDTODEVICE, encoded + b"\x00")

    if system == "windows":
        if not inspection.bind_interface_index or inspection.bind_interface_index <= 0:
            raise OSError("missing Windows interface index")
        idx = int(inspection.bind_interface_index)
        if is_ipv6:
            # Microsoft Learn (ws2ipdef.h): IPV6_UNICAST_IF uses host byte order.
            return (socket.IPPROTO_IPV6, WINDOWS_IPV6_UNICAST_IF, struct.pack("=I", idx))
        # Microsoft Learn (ws2ipdef.h): IP_UNICAST_IF requires network byte order.
        return (socket.IPPROTO_IP, WINDOWS_IP_UNICAST_IF, struct.pack("!I", idx))

    raise OSError(f"unsupported platform for socket binding: {system}")


def bind_socket_to_interface(
    sock: Any,
    inspection: PortalRouteInspection,
    *,
    setsockopt_fn: SetsockoptFn | None = None,
) -> None:
    """Apply platform physical-interface ``setsockopt`` to ``sock``."""
    apply_opt = _default_setsockopt if setsockopt_fn is None else setsockopt_fn
    family = getattr(sock, "family", socket.AF_INET)
    level, optname, optval = build_socket_bind_option(inspection, address_family=family)
    apply_opt(sock, level, optname, optval)


def diagnose_portal_binding(
    host: str,
    *,
    system_name: str | None = None,
    runner: RunnerFn | None = None,
    resolver: ResolverFn | None = None,
    nametoindex: NameToIndexFn | None = None,
    socket_factory: SocketFactoryFn | None = None,
    setsockopt_fn: SetsockoptFn | None = None,
) -> PortalBindingDiagnosis:
    """Inspect route to ``host`` and dry-run ``setsockopt`` without network I/O."""
    inspection = inspect_portal_route(
        host,
        system_name=system_name,
        runner=runner,
        resolver=resolver,
        nametoindex=nametoindex,
    )
    if not inspection.bind_supported:
        return PortalBindingDiagnosis(
            inspection=inspection,
            probe_attempted=False,
            bind_ready=False,
        )

    host_system = normalize_system_name(None)
    can_probe = (
        setsockopt_fn is not None
        or socket_factory is not None
        or inspection.system_name == host_system
    )
    if not can_probe:
        return PortalBindingDiagnosis(
            inspection=inspection,
            probe_attempted=False,
            bind_ready=True,
        )

    family = socket.AF_INET6 if ":" in inspection.target_ip else socket.AF_INET
    make_socket = socket.socket if socket_factory is None else socket_factory
    sock = None
    try:
        sock = make_socket(family, socket.SOCK_STREAM)
        bind_socket_to_interface(sock, inspection, setsockopt_fn=setsockopt_fn)
    except OSError as exc:
        return PortalBindingDiagnosis(
            inspection=inspection,
            probe_attempted=True,
            bind_ready=False,
            probe_error=f"{type(exc).__name__}: {exc}",
        )
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    return PortalBindingDiagnosis(
        inspection=inspection,
        probe_attempted=True,
        bind_ready=True,
    )


def format_portal_binding_lines(diagnosis: PortalBindingDiagnosis) -> list[str]:
    """Render plain-Chinese diagnostic lines for CLI ``doctor`` and GUI logs."""
    ins = diagnosis.inspection
    if not ins.host:
        return []

    lines: list[str] = []
    route_label = ins.route_interface
    if ins.route_interface_description and ins.route_interface_description not in route_label:
        route_label = f"{route_label} ({ins.route_interface_description})".strip()

    if ins.fake_ip_detected:
        lines.append(
            f"认证路由 ({ins.host}): [提示] 域名解析结果含代理 Fake-IP {ins.target_ip}"
            + (f"（出口 {route_label}）" if route_label else "")
        )
    elif ins.route_is_tun:
        lines.append(
            f"认证路由 ({ins.host}): [提示] 当前默认出口为 TUN/VPN 虚拟网卡 {route_label or '未知'}"
        )
    elif route_label:
        lines.append(f"认证路由 ({ins.host}): [正常] 当前出口为物理网卡 {route_label}")
    else:
        detail = f"（{ins.fallback_reason}）" if ins.fallback_reason else ""
        lines.append(f"认证路由 ({ins.host}): [未知] 未确认出口网卡{detail}")

    if diagnosis.bind_ready and ins.bind_interface:
        if diagnosis.probe_attempted:
            if ins.route_is_tun:
                lines.append(
                    f"物理网卡绑定: [选项可用] 本地 socket 绑定 {ins.bind_interface} 选项测试通过；"
                    f"认证建连时将尝试绑定该物理网卡（若直连不可达会自动回退默认路由）"
                )
            else:
                lines.append(
                    f"物理网卡绑定: [选项可用] 本地 socket 绑定 {ins.bind_interface} 选项测试通过"
                )
        else:
            lines.append(
                f"物理网卡绑定: [待建连验证] 已选定物理网卡 {ins.bind_interface}，将在认证建连时尝试绑定"
            )
    else:
        reason = diagnosis.probe_error or ins.fallback_reason or "当前环境不支持物理网卡绑定"
        target = f" {ins.bind_interface}" if ins.bind_interface else ""
        lines.append(
            f"物理网卡绑定: [不可用/将回退] 未能绑定物理网卡{target}（{reason}），认证请求将使用系统默认路由"
        )

    if diagnosis.needs_direct_rule_hint and ins.direct_rule_hint:
        lines.append(
            f"直连规则建议: 请在代理/TUN 客户端中将认证服务器设为直连（例如 {ins.direct_rule_hint}）"
        )

    return lines


def _set_standard_socket_options(sock: Any, options: Sequence[tuple[Any, ...]] | None) -> None:
    if not options:
        return
    for opt in options:
        sock.setsockopt(*opt)


def _apply_timeout_and_source(
    sock: Any,
    timeout: Any,
    source_address: tuple[str, int] | None,
) -> None:
    if isinstance(timeout, (int, float)) or timeout is None:
        sock.settimeout(timeout)
    if source_address:
        sock.bind(source_address)


class _BoundConnectionMixin:
    """urllib3 connection mixin binding sockets to a physical interface via weakref."""

    _portal_adapter_ref: weakref.ReferenceType[PortalDirectHTTPAdapter] | None = None
    _portal_mode = "unknown"

    def request(self, method: str, url: str, *args: Any, **kwargs: Any) -> None:
        super().request(method, url, *args, **kwargs)
        if method == "POST":
            portal_trace.request_sent(url, self.sock, self._portal_mode)

    def _new_conn(self) -> socket.socket:
        self._portal_mode = "unknown"
        ref = self._portal_adapter_ref
        adapter = ref() if ref is not None else None
        if adapter is None or not adapter.host:
            return super()._new_conn()  # type: ignore[misc]

        dns_host = getattr(self, "_dns_host", self.host)
        if isinstance(dns_host, str) and dns_host.startswith("["):
            dns_host = dns_host.strip("[]")

        try:
            sock, self._portal_mode = adapter._connect_socket(
                host=dns_host,
                port=self.port,
                timeout=self.timeout,
                source_address=self.source_address,
                socket_options=self.socket_options,
            )
            return sock
        except socket.gaierror as exc:
            name_err = getattr(urllib3_exceptions, "NameResolutionError", None)
            if name_err is not None:
                raise name_err(self.host, self, exc) from exc
            raise urllib3_exceptions.NewConnectionError(
                self, f"Failed to establish a new connection: {exc}"
            ) from exc
        except TimeoutError as exc:
            raise urllib3_exceptions.ConnectTimeoutError(
                self,
                f"Connection to {self.host} timed out. (connect timeout={self.timeout})",
            ) from exc
        except OSError as exc:
            raise urllib3_exceptions.NewConnectionError(
                self, f"Failed to establish a new connection: {exc}"
            ) from exc


class PortalDirectHTTPAdapter(HTTPAdapter):
    """Requests ``HTTPAdapter`` binding sockets to the campus physical interface.

    Resolves destination candidates once per connection attempt, inspects the
    route for each candidate IP's actual address family, and applies the
    matching platform ``setsockopt``. Binding or bound-connect failures fall
    back per candidate IP without altering any system route, DNS, or proxy.
    """

    def __init__(
        self,
        host: str = "",
        *,
        inspection: PortalRouteInspection | None = None,
        route_inspector: Callable[..., PortalRouteInspection] | None = None,
        setsockopt_fn: SetsockoptFn | None = None,
        socket_factory: SocketFactoryFn | None = None,
        getaddrinfo_fn: GetAddrInfoFn | None = None,
        state: PortalBindRuntimeState | None = None,
        **kwargs: Any,
    ) -> None:
        self.host = (host or "").strip()
        self._fixed_inspection = inspection
        self._route_inspector = route_inspector
        self._setsockopt_fn = setsockopt_fn
        self._socket_factory = socket.socket if socket_factory is None else socket_factory
        self._getaddrinfo_fn = socket.getaddrinfo if getaddrinfo_fn is None else getaddrinfo_fn
        self.state = PortalBindRuntimeState(inspection=inspection) if state is None else state
        if inspection is not None and self.state.inspection is None:
            self.state.inspection = inspection
        super().__init__(**kwargs)

    def _inspect_candidate(
        self,
        candidate_ip: str = "",
        *,
        connect_host: str = "",
    ) -> PortalRouteInspection:
        portal_hostname = extract_portal_hostname(self.host)
        effective_connect_host = (connect_host or "").strip().strip("[]")
        is_external_probe = bool(
            effective_connect_host
            and portal_hostname
            and effective_connect_host.lower() != portal_hostname.lower()
        )

        # When probing an external captive-portal check URL (e.g. www.baidu.com)
        # while self.host is an IP literal (e.g. 172.16.54.18), check Fake-IP
        # against the actual external domain being connected to!
        if is_external_probe and candidate_ip:
            connect_is_domain = False
            try:
                _parse_unscoped_ip(effective_connect_host)
            except ValueError:
                connect_is_domain = True
            if connect_is_domain:
                try:
                    cand_obj = _parse_unscoped_ip(candidate_ip)
                except ValueError:
                    cand_obj = None
                if isinstance(cand_obj, ipaddress.IPv4Address) and cand_obj in FAKE_IP_NETWORK:
                    probe_rule = format_direct_rule_hint(effective_connect_host)
                    portal_rule = format_direct_rule_hint(self.host)
                    combined_rule = (
                        f"{probe_rule} 与 {portal_rule}"
                        if probe_rule and portal_rule and probe_rule != portal_rule
                        else (probe_rule or portal_rule)
                    )
                    reason = (
                        f"探测域名 {effective_connect_host} 被解析为代理 Fake-IP（{candidate_ip}），"
                        "跳过物理网卡绑定并回退系统默认路由"
                    )
                    fake_ins = PortalRouteInspection(
                        host=self.host,
                        hostname=effective_connect_host,
                        target_ip=candidate_ip,
                        system_name=normalize_system_name(None),
                        route_is_tun=True,
                        fake_ip_detected=True,
                        bind_supported=False,
                        fallback_reason=reason,
                        direct_rule_hint=combined_rule,
                    )
                    cache_key = f"{effective_connect_host}:{candidate_ip}"
                    self.state.inspections_by_ip[cache_key] = fake_ins
                    self.state.inspection = fake_ins
                    self.state.record_fallback(reason, combined_rule)
                    return fake_ins

        if self._fixed_inspection is not None:
            if (
                is_external_probe
                or not candidate_ip
                or not self._fixed_inspection.target_ip
                or self._fixed_inspection.target_ip == candidate_ip
            ):
                self.state.inspection = self._fixed_inspection
                return self._fixed_inspection

        # For external captive-portal probes (whose real IP is non-Fake-IP),
        # inspect the route for the configured campus portal host when its
        # address family matches, or inspect the probe target IP's route so the
        # bound socket always matches the socket's address family.
        inspect_target_host = effective_connect_host if is_external_probe else self.host
        cache_key = f"{inspect_target_host}:{candidate_ip or '__default__'}"
        cached = self.state.inspections_by_ip.get(cache_key)
        if cached is not None:
            self.state.inspection = cached
            return cached

        if self._route_inspector is not None:
            try:
                inspection = self._route_inspector(inspect_target_host, candidate_ip)
            except TypeError:
                inspection = self._route_inspector(inspect_target_host)
        else:
            inspection = inspect_portal_route(inspect_target_host, resolved_ip=candidate_ip)

        if is_external_probe:
            probe_rule = format_direct_rule_hint(effective_connect_host)
            portal_rule = format_direct_rule_hint(self.host)
            combined_rule = (
                f"{probe_rule} 与 {portal_rule}"
                if probe_rule and portal_rule and probe_rule != portal_rule
                else (portal_rule or probe_rule)
            )
        else:
            combined_rule = inspection.direct_rule_hint or format_direct_rule_hint(self.host)

        self.state.inspections_by_ip[cache_key] = inspection
        self.state.inspection = inspection

        if not inspection.bind_supported:
            if inspection.route_is_tun or inspection.fake_ip_detected or inspection.fallback_reason:
                self.state.record_fallback(
                    inspection.fallback_reason or "物理网卡绑定不可用，已回退系统默认路由",
                    combined_rule,
                )
        elif inspection.route_is_tun:
            logger.info(
                "检测到目标 %s (%s) 默认走虚拟网卡 %s，将尝试绑定物理网卡 %s",
                inspect_target_host,
                inspection.target_ip or candidate_ip,
                inspection.route_interface,
                inspection.bind_interface,
            )
        return inspection

    def get_inspection(self, candidate_ip: str = "") -> PortalRouteInspection:
        if not candidate_ip and self.state.inspection is not None:
            return self.state.inspection
        return self._inspect_candidate(candidate_ip)

    def fallback_direct_rule_hint(self) -> str:
        """Return a DIRECT rule hint whenever socket binding fell back or TUN/Fake-IP blocked binding."""
        ins = self.state.inspection
        default_hint = (
            self.state.fallback_hint
            or (ins.direct_rule_hint if ins else "")
            or format_direct_rule_hint(self.host)
        )
        if self.state.fell_back:
            return default_hint
        if ins is not None and (ins.route_is_tun or ins.fake_ip_detected) and not ins.bind_supported:
            return ins.direct_rule_hint or default_hint
        return ""

    def fallback_summary(self) -> str:
        """Return human-readable fallback reason + DIRECT rule hint when fallback occurred."""
        hint = self.fallback_direct_rule_hint()
        if not hint and not self.state.fell_back:
            return ""
        reason = self.state.fallback_error
        if not reason and self.state.inspection is not None:
            reason = self.state.inspection.fallback_reason
        parts: list[str] = []
        if reason:
            parts.append(reason)
        if hint:
            parts.append(f"请在代理软件添加直连规则: {hint}")
        return "；".join(parts)

    def _connect_socket(
        self,
        *,
        host: str,
        port: int,
        timeout: Any,
        source_address: tuple[str, int] | None,
        socket_options: Sequence[tuple[Any, ...]] | None,
    ) -> tuple[socket.socket, str]:
        """Return this socket's binding outcome, independent of earlier candidates."""
        family = allowed_gai_family()
        addrinfos = self._getaddrinfo_fn(host, port, family, socket.SOCK_STREAM)
        if not addrinfos:
            raise OSError("getaddrinfo returns an empty list")

        last_err: OSError | None = None
        for af, socktype, proto, _canonname, sa in addrinfos:
            candidate_ip = str(sa[0]).split("%", 1)[0] if sa else ""
            inspection = self._inspect_candidate(candidate_ip, connect_host=host)
            target_key = f"{af}:{candidate_ip}:{inspection.bind_interface}"

            sock = None
            bound_this_attempt = False
            mode = "default"
            if target_key in self.state.disabled_targets:
                mode = "disabled"
            elif inspection.fake_ip_detected:
                mode = "fake_ip"
            elif not inspection.bind_supported and (inspection.route_is_tun or inspection.fallback_reason):
                mode = "unavailable"
            try:
                sock = self._socket_factory(af, socktype, proto)
                _set_standard_socket_options(sock, socket_options)

                if inspection.bind_supported and target_key not in self.state.disabled_targets:
                    try:
                        bind_socket_to_interface(
                            sock,
                            inspection,
                            setsockopt_fn=self._setsockopt_fn,
                        )
                        bound_this_attempt = True
                        mode = "bound"
                    except OSError as bind_exc:
                        mode = "bind_failed"
                        self.state.disabled_targets.add(target_key)
                        self.state.record_fallback(
                            f"绑定物理网卡 {inspection.bind_interface} 失败"
                            f"（{type(bind_exc).__name__}: {bind_exc}），已回退系统默认路由",
                            inspection.direct_rule_hint or format_direct_rule_hint(self.host),
                        )

                _apply_timeout_and_source(sock, timeout, source_address)
                sock.connect(sa)
                if bound_this_attempt:
                    self.state.bound_succeeded = True
                return sock, mode
            except OSError as conn_exc:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

                if bound_this_attempt:
                    # Bound TCP connect failed before any HTTP payload was sent;
                    # disable binding for this candidate only and retry unbound once.
                    self.state.disabled_targets.add(target_key)
                    self.state.record_fallback(
                        f"通过物理网卡 {inspection.bind_interface} 连接 {candidate_ip} 失败"
                        f"（{type(conn_exc).__name__}: {conn_exc}），已回退系统默认路由",
                        inspection.direct_rule_hint or format_direct_rule_hint(self.host),
                    )
                    fallback_sock = None
                    try:
                        fallback_sock = self._socket_factory(af, socktype, proto)
                        _set_standard_socket_options(fallback_sock, socket_options)
                        _apply_timeout_and_source(fallback_sock, timeout, source_address)
                        fallback_sock.connect(sa)
                        return fallback_sock, "connect_failed"
                    except OSError as fallback_exc:
                        last_err = fallback_exc
                        if fallback_sock is not None:
                            try:
                                fallback_sock.close()
                            except OSError:
                                pass
                        continue

                last_err = conn_exc

        assert last_err is not None
        raise last_err

    def init_poolmanager(
        self,
        connections: int,
        maxsize: int,
        block: bool = DEFAULT_POOLBLOCK,
        **pool_kwargs: Any,
    ) -> None:
        self._pool_connections = connections
        self._pool_maxsize = maxsize
        self._pool_block = block

        weak_adapter = weakref.ref(self)

        class BoundHTTPConnection(_BoundConnectionMixin, HTTPConnection):
            _portal_adapter_ref = weak_adapter

        class BoundHTTPSConnection(_BoundConnectionMixin, HTTPSConnection):
            _portal_adapter_ref = weak_adapter

        class BoundHTTPConnectionPool(HTTPConnectionPool):
            ConnectionCls = BoundHTTPConnection

        class BoundHTTPSConnectionPool(HTTPSConnectionPool):
            ConnectionCls = BoundHTTPSConnection

        poolmanager = PoolManager(
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            **pool_kwargs,
        )
        poolmanager.pool_classes_by_scheme = {
            "http": BoundHTTPConnectionPool,
            "https": BoundHTTPSConnectionPool,
        }
        self.poolmanager = poolmanager
