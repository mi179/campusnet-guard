"""用 Win32 读取网卡和 IPv4 路由。

中文 Windows 的 ipconfig / route print 走 OEM 代码页（简体中文是 cp936）。
用 UTF-8 去解会把「以太网」解成乱码，物理网卡就从候选里消失。
这里改走 GetAdaptersAddresses、GetIpForwardTable2 和 GetBestRoute2，
名称本来就是 Unicode。API 不可用、或者一块物理网卡都没有时返回 None，
调用方再退回按代码页解码的文本。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import (
    POINTER,
    Structure,
    Union,
    c_int,
    c_uint8,
    c_uint16,
    c_uint32,
    c_uint64,
    c_void_p,
)
from dataclasses import dataclass, field

from campusnet_guard.netpath import Adapter, Route, classify_adapter

AF_INET = 2
GAA_FLAG_INCLUDE_PREFIX = 0x10
GAA_FLAG_INCLUDE_GATEWAYS = 0x80
ERROR_BUFFER_OVERFLOW = 111
IF_TYPE_ETHERNET = 6
IF_TYPE_IEEE80211 = 71
IF_TYPE_PPP = 23
IF_TYPE_LOOPBACK = 24
IF_TYPE_PROP_VIRTUAL = 53
IF_TYPE_TUNNEL = 131
IF_OPER_UP = 1
IF_OPER_UNKNOWN = 4
_VIRTUAL_IFTYPES = frozenset({IF_TYPE_PPP, IF_TYPE_PROP_VIRTUAL, IF_TYPE_TUNNEL})
_USABLE_OPER = frozenset({IF_OPER_UP, IF_OPER_UNKNOWN})


class SOCKADDR_IN(Structure):
    _fields_ = [
        ("sin_family", c_uint16),
        ("sin_port", c_uint16),
        ("sin_addr", c_uint32),
        ("sin_zero", c_uint8 * 8),
    ]


class SOCKADDR_IN6(Structure):
    _fields_ = [
        ("sin6_family", c_uint16),
        ("sin6_port", c_uint16),
        ("sin6_flowinfo", c_uint32),
        ("sin6_addr", c_uint8 * 16),
        ("sin6_scope_id", c_uint32),
    ]


class SOCKADDR_INET(Union):
    """与 Windows 的 SOCKADDR_INET 对齐。不要把 sockaddr 写成裸字节，对齐会差 2。"""

    _fields_ = [
        ("Ipv4", SOCKADDR_IN),
        ("Ipv6", SOCKADDR_IN6),
        ("si_family", c_uint16),
    ]


class IP_ADDRESS_PREFIX(Structure):
    _fields_ = [
        ("Prefix", SOCKADDR_INET),
        ("PrefixLength", c_uint8),
    ]


class SOCKET_ADDRESS(Structure):
    _fields_ = [
        ("lpSockaddr", c_void_p),
        ("iSockaddrLength", c_int),
    ]


class MIB_IPFORWARD_ROW2(Structure):
    """ULONG 用 4 字节整数。Linux 上的 c_ulong 是 8 字节，不能拿来对 Windows ABI。"""

    _fields_ = [
        ("InterfaceLuid", c_uint64),
        ("InterfaceIndex", c_uint32),
        ("DestinationPrefix", IP_ADDRESS_PREFIX),
        ("NextHop", SOCKADDR_INET),
        ("SitePrefixLength", c_uint8),
        ("ValidLifetime", c_uint32),
        ("PreferredLifetime", c_uint32),
        ("Metric", c_uint32),
        ("Protocol", c_uint32),
        ("Loopback", c_uint8),
        ("AutoconfigureAddress", c_uint8),
        ("Publish", c_uint8),
        ("Immortal", c_uint8),
        ("Age", c_uint32),
        ("Origin", c_uint32),
    ]


class IP_ADAPTER_ADDRESSES(Structure):
    """只声明到 FirstGatewayAddress。后面的字段不用，偏移必须和 64 位 Windows 一致。"""

    _fields_ = [
        ("Length", c_uint32),
        ("IfIndex", c_uint32),
        ("Next", c_void_p),
        ("AdapterName", c_void_p),
        ("FirstUnicastAddress", c_void_p),
        ("FirstAnycastAddress", c_void_p),
        ("FirstMulticastAddress", c_void_p),
        ("FirstDnsServerAddress", c_void_p),
        ("DnsSuffix", c_void_p),
        ("Description", c_void_p),
        ("FriendlyName", c_void_p),
        ("PhysicalAddress", c_uint8 * 8),
        ("PhysicalAddressLength", c_uint32),
        ("Flags", c_uint32),
        ("Mtu", c_uint32),
        ("IfType", c_uint32),
        ("OperStatus", c_uint32),
        ("Ipv6IfIndex", c_uint32),
        ("ZoneIndices", c_uint32 * 16),
        ("FirstPrefix", c_void_p),
        ("TransmitLinkSpeed", c_uint64),
        ("ReceiveLinkSpeed", c_uint64),
        ("FirstWinsServerAddress", c_void_p),
        ("FirstGatewayAddress", c_void_p),
    ]


class _ADDRESS_NODE(Structure):
    """单播、网关、DNS 这几条链表的公共头：8 字节对齐，Next 在 8，地址在 16。"""

    _fields_ = [
        ("Length", c_uint32),
        ("Flags", c_uint32),
        ("Next", c_void_p),
        ("Address", SOCKET_ADDRESS),
    ]


@dataclass
class _RawNic:
    ifindex: int
    name: str
    description: str
    if_type: int
    oper: int
    driver: str = ""
    ipv4: list[str] = field(default_factory=list)
    gateways: list[str] = field(default_factory=list)
    dns: list[str] = field(default_factory=list)


_HARDWARE_IFTYPES = frozenset({IF_TYPE_ETHERNET, IF_TYPE_IEEE80211})
_NET_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}"


def kind_for_nic(
    name: str,
    description: str = "",
    if_type: int = 0,
    *,
    has_address: bool = False,
    has_gateway: bool = False,
    oper_up: bool = False,
    driver: str = "",
) -> str:
    """以太网和 Wi-Fi 硬件才可能是物理网卡。其余 IfType，以及远程工具的驱动名，都当虚拟网卡。

    剩下的以太网 / WLAN，只要有可用 IPv4 和网关，就当物理网卡。
    不要求 Dhcpv4Enabled：校园网静态地址也要能选中。
    """
    named = classify_adapter(name, description, driver)
    if if_type == IF_TYPE_LOOPBACK or named == "loopback":
        return "loopback"
    if named == "virtual" or if_type in _VIRTUAL_IFTYPES:
        return "virtual"
    # 不认识的类型（不是以太网 / 802.11，也不是没读到 IfType）默认当虚拟网卡。
    if if_type and if_type not in _HARDWARE_IFTYPES:
        return "virtual"
    usable = has_address and has_gateway and oper_up
    if usable and if_type in _HARDWARE_IFTYPES:
        return "physical"
    if usable and named == "physical":
        return "physical"
    return "unknown" if named == "physical" else named


def read_windows_snapshot(portal_ip: str | None = None) -> tuple[list[Adapter], list[Route]] | None:
    """成功且至少有一块物理网卡时返回 (adapters, routes)。否则返回 None。"""
    if not sys.platform.startswith("win"):
        return None
    try:
        nics = _read_adapters()
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return None
    try:
        routes = _read_routes(nics, portal_ip)
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        routes = []
    adapters = _adapters_from(nics, routes)
    if not any(adapter.kind == "physical" for adapter in adapters):
        return None
    return adapters, routes


def _dll():
    library = ctypes.WinDLL("iphlpapi")
    library.GetAdaptersAddresses.argtypes = [c_uint32, c_uint32, c_void_p, c_void_p, POINTER(c_uint32)]
    library.GetAdaptersAddresses.restype = c_uint32
    library.GetIpForwardTable2.argtypes = [c_uint16, POINTER(c_void_p)]
    library.GetIpForwardTable2.restype = c_uint32
    library.FreeMibTable.argtypes = [c_void_p]
    library.FreeMibTable.restype = None
    library.GetBestRoute2.argtypes = [
        c_void_p,
        c_uint32,
        c_void_p,
        POINTER(SOCKADDR_INET),
        c_uint32,
        POINTER(MIB_IPFORWARD_ROW2),
        POINTER(SOCKADDR_INET),
    ]
    library.GetBestRoute2.restype = c_uint32
    return library


def _read_adapters() -> list[_RawNic]:
    library = _dll()
    size = c_uint32(16 * 1024)
    buffer = None
    for _ in range(8):
        buffer = ctypes.create_string_buffer(size.value)
        code = library.GetAdaptersAddresses(
            AF_INET,
            GAA_FLAG_INCLUDE_PREFIX | GAA_FLAG_INCLUDE_GATEWAYS,
            None,
            ctypes.cast(buffer, c_void_p),
            ctypes.byref(size),
        )
        if code == ERROR_BUFFER_OVERFLOW:
            continue
        if code != 0:
            raise OSError(code)
        break
    else:
        raise OSError(ERROR_BUFFER_OVERFLOW)
    if buffer is None:
        raise OSError(ERROR_BUFFER_OVERFLOW)
    found: list[_RawNic] = []
    current = ctypes.addressof(buffer)
    seen: set[int] = set()
    while current and current not in seen and len(found) < 128:
        seen.add(current)
        item = IP_ADAPTER_ADDRESSES.from_address(current)
        description = _wide(item.Description)
        driver = _driver_for_guid(_ascii(item.AdapterName))
        nic = _RawNic(
            ifindex=int(item.IfIndex),
            name=_wide(item.FriendlyName) or description or str(int(item.IfIndex)),
            description=description,
            if_type=int(item.IfType),
            oper=int(item.OperStatus),
            driver=driver,
            ipv4=_address_list(item.FirstUnicastAddress),
            gateways=_address_list(item.FirstGatewayAddress),
            dns=_address_list(item.FirstDnsServerAddress),
        )
        found.append(nic)
        current = int(item.Next or 0)
    return found


def _read_routes(nics: list[_RawNic], portal_ip: str | None) -> list[Route]:
    library = _dll()
    table = c_void_p()
    code = library.GetIpForwardTable2(AF_INET, ctypes.byref(table))
    routes: list[Route] = []
    if code == 0 and table.value:
        try:
            routes = _routes_from_table(table.value, nics)
        finally:
            library.FreeMibTable(table)
    if portal_ip:
        extra = _best_route(library, portal_ip, nics)
        if extra is not None and not _same_route(extra, routes):
            routes.append(extra)
    return routes


def _routes_from_table(base: int, nics: list[_RawNic]) -> list[Route]:
    count = min(int(c_uint32.from_address(base).value), 4096)
    row_size = ctypes.sizeof(MIB_IPFORWARD_ROW2)
    by_index = {nic.ifindex: nic for nic in nics}
    routes: list[Route] = []
    for index in range(count):
        row = MIB_IPFORWARD_ROW2.from_address(base + 8 + index * row_size)
        parsed = _route_from_row(row, by_index)
        if parsed is not None:
            routes.append(parsed)
    return routes


def _best_route(library, portal_ip: str, nics: list[_RawNic]) -> Route | None:
    parts = portal_ip.split(".")
    if len(parts) != 4:
        return None
    try:
        octets = [int(part) for part in parts]
    except ValueError:
        return None
    if any(part < 0 or part > 255 for part in octets):
        return None
    destination = SOCKADDR_INET()
    _fill_ipv4(destination, octets)
    best = MIB_IPFORWARD_ROW2()
    source = SOCKADDR_INET()
    code = library.GetBestRoute2(None, 0, None, ctypes.byref(destination), 0, ctypes.byref(best), ctypes.byref(source))
    if code != 0:
        return None
    return _route_from_row(best, {nic.ifindex: nic for nic in nics})


def _route_from_row(row: MIB_IPFORWARD_ROW2, by_index: dict[int, _RawNic]) -> Route | None:
    prefix = int(row.DestinationPrefix.PrefixLength)
    if prefix > 32:
        return None
    destination = _ipv4_from_inet(row.DestinationPrefix.Prefix)
    if prefix == 0:
        destination = "0.0.0.0"
    elif not destination:
        return None
    hop = _ipv4_from_inet(row.NextHop)
    if hop == "0.0.0.0":
        hop = ""
    nic = by_index.get(int(row.InterfaceIndex))
    source = nic.ipv4[0] if nic and nic.ipv4 else ""
    interface = nic.name if nic else (source or str(int(row.InterfaceIndex)))
    return Route(
        destination=destination,
        prefix=prefix,
        gateway=hop,
        interface=interface,
        source=source,
        metric=int(row.Metric),
    )


def _adapters_from(nics: list[_RawNic], routes: list[Route]) -> list[Adapter]:
    adapters: list[Adapter] = []
    for nic in nics:
        has_gateway = any(ip and ip != "0.0.0.0" for ip in nic.gateways) or any(
            route.gateway and (route.interface == nic.name or route.source in nic.ipv4)
            for route in routes
        )
        kind = kind_for_nic(
            nic.name,
            nic.description,
            nic.if_type,
            has_address=bool(nic.ipv4),
            has_gateway=has_gateway,
            oper_up=nic.oper in _USABLE_OPER,
            driver=nic.driver,
        )
        adapters.append(Adapter(
            nic.name,
            tuple(nic.ipv4),
            kind,
            _merge_text(nic.description, nic.driver),
            tuple(nic.dns),
        ))
    return adapters


def _same_route(candidate: Route, routes: list[Route]) -> bool:
    for route in routes:
        if (
            route.destination == candidate.destination
            and route.prefix == candidate.prefix
            and route.gateway == candidate.gateway
            and route.interface == candidate.interface
        ):
            return True
    return False


def _address_list(head: int) -> list[str]:
    found: list[str] = []
    current = int(head or 0)
    seen: set[int] = set()
    while current and current not in seen and len(found) < 32:
        seen.add(current)
        node = _ADDRESS_NODE.from_address(current)
        address = _ipv4_from_socket(node.Address)
        if address and address not in found:
            found.append(address)
        current = int(node.Next or 0)
    return found


def _ipv4_from_socket(address: SOCKET_ADDRESS) -> str:
    if not address.lpSockaddr or int(address.iSockaddrLength) < 8:
        return ""
    raw = ctypes.string_at(address.lpSockaddr, int(address.iSockaddrLength))
    return _ipv4_bytes(raw)


def _ipv4_from_inet(value: SOCKADDR_INET) -> str:
    return _ipv4_bytes(bytes(value))


def _ipv4_bytes(raw: bytes) -> str:
    if len(raw) < 8:
        return ""
    family = int.from_bytes(raw[0:2], "little")
    if family != AF_INET:
        return ""
    text = ".".join(str(part) for part in raw[4:8])
    if text.startswith("127.") or text.startswith("169.254.") or text == "0.0.0.0":
        return ""
    return text


def _fill_ipv4(value: SOCKADDR_INET, octets: list[int]) -> None:
    raw = bytearray(ctypes.sizeof(SOCKADDR_INET))
    raw[0:2] = (AF_INET).to_bytes(2, "little")
    raw[4:8] = bytes(octets)
    ctypes.memmove(ctypes.addressof(value), bytes(raw), len(raw))


def _wide(pointer: int) -> str:
    if not pointer:
        return ""
    return ctypes.wstring_at(pointer)


def _ascii(pointer: int) -> str:
    if not pointer:
        return ""
    return ctypes.string_at(pointer).decode("ascii", errors="replace")


def _merge_text(description: str, driver: str) -> str:
    text = description.strip()
    for piece in driver.split():
        if piece and piece.lower() not in text.lower():
            text = f"{text} {piece}".strip()
    return text


def _driver_for_guid(guid: str) -> str:
    """只读网卡类注册表里的 ComponentId 和 DriverDesc。失败就当没有驱动名。"""
    if not guid or not sys.platform.startswith("win"):
        return ""
    try:
        import winreg
    except ImportError:
        return ""
    wanted = guid.strip().strip("{}").lower()
    if not wanted:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _NET_CLASS) as root:
            count = winreg.QueryInfoKey(root)[0]
            for index in range(count):
                subkey = winreg.EnumKey(root, index)
                if not subkey.isdigit():
                    continue
                with winreg.OpenKey(root, subkey) as key:
                    instance = _reg_value(key, "NetCfgInstanceId").strip().strip("{}").lower()
                    if instance != wanted:
                        continue
                    return " ".join(
                        part for part in (
                            _reg_value(key, "ComponentId"),
                            _reg_value(key, "DriverDesc"),
                        ) if part
                    )
    except OSError:
        return ""
    return ""


def _reg_value(key: object, name: str) -> str:
    import winreg

    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return str(value).strip()
