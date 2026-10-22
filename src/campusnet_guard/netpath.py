"""选择登录要用的物理网卡，并说明 TUN / 虚拟网卡为什么会挡住门户。

只读取路由、地址和代理。不修改系统网络。mihomo 在 Windows 和 Linux 上
未指定设备名时，网卡名是 Meta（源码变量 InterfaceName）。
"""

from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlsplit

FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")
# MetaCubeX/mihomo listener/sing_tun/server.go: var InterfaceName = "Meta"
MIHOMO_DEVICE_NAME = "Meta"

_META_NAME = re.compile(r"^meta\d*$", re.IGNORECASE)
_VIRTUAL = re.compile(
    r"(tun|tap|wintun|utun|wireguard|\bwg\d*\b|tailscale|zerotier|clash|mihomo|"
    r"sing-?box|sing[-_]?tun|xray|v2ray|warp|vmnet|vmware|vethernet|hyper-?v|virtualbox|"
    r"vbox|docker|veth|virbr|npcap|bluetooth|teredo|isatap|\bvpn\b|wsl|"
    r"xunyou|qiyou|leigod|gamepp|gearup|exitlag|noping|wtfast|mudfish|pingzapper|"
    r"迅游|奇游|雷神|腾讯加速|网易uu|uu加速|海豚|"
    r"todesk|sunlogin|向日葵|pgy|蒲公英|oraypgy|oraybox|radmin|hamachi|logmein|\bham\d+\b|"
    r"\bzt[0-9a-z]{4,}\b|"
    r"openvpn|ovpn|tap0901|parsec|rustdesk|anydesk|teamviewer)",
    re.IGNORECASE,
)
# 显示名按这个顺序匹配。产品自己的中文名来自 FriendlyName，不是系统本地化的 ipconfig 标题。
_TOOL_RULES = tuple(
    (re.compile(pattern, re.IGNORECASE), label)
    for pattern, label in (
        (r"todesk", "ToDesk"),
        (r"sunlogin|向日葵", "向日葵"),
        (r"pgy|蒲公英|oraypgy|oraybox", "蒲公英"),
        (r"zerotier|\bzt[0-9a-z]{4,}\b", "ZeroTier"),
        (r"tailscale", "Tailscale"),
        (r"radmin", "Radmin VPN"),
        (r"hamachi|logmein|\bham\d+\b", "Hamachi"),
        (r"wireguard|\bwg\d*\b", "WireGuard"),
        (r"ovpn-dco|openvpn|tap-windows|tap0901|ovpn\d*", "OpenVPN"),
        (r"parsec", "Parsec"),
        (r"rustdesk", "RustDesk"),
        (r"anydesk", "AnyDesk"),
        (r"teamviewer", "TeamViewer"),
        (r"xunyou|迅游", "迅游"),
        (r"qiyou|奇游", "奇游"),
        (r"leigod|雷神", "雷神"),
        (r"网易uu|uu加速", "UU加速器"),
        (r"腾讯加速", "腾讯加速器"),
        (r"gamepp", "GamePP"),
        (r"海豚", "海豚加速器"),
        (r"gearup", "GearUP"),
        (r"exitlag", "ExitLag"),
        (r"noping", "NoPing"),
        (r"wtfast", "WTFast"),
        (r"mudfish", "Mudfish"),
        (r"pingzapper", "Pingzapper"),
        (r"sing-?box|sing[-_]?tun", "sing-box"),
        (r"virtualbox|\bvbox\b", "VirtualBox"),
        (r"vmware|vmnet", "VMware"),
        (r"hyper-?v|vethernet", "Hyper-V"),
    )
)
_SINGBOX = re.compile(r"sing-?box|sing[-_]?tun|wintun", re.IGNORECASE)
_PHYSICAL = re.compile(
    r"^(eth\d*|en\d*|eno\d*|ens\d*|enp\S*|em\d*|wlan\d*|wlp\S*|wl\S*|"
    r"wifi\d*|wi-fi|ethernet|usb\d*|wwan\d*|以太网|wlan)$",
    re.IGNORECASE,
)
_IPV4 = re.compile(r"\d+\.\d+\.\d+\.\d+")


@dataclass(frozen=True)
class Adapter:
    name: str
    ipv4: tuple[str, ...] = ()
    kind: str = "unknown"  # physical, virtual, loopback, unknown
    description: str = ""
    dns: tuple[str, ...] = ()


@dataclass(frozen=True)
class Route:
    destination: str
    prefix: int
    gateway: str = ""
    interface: str = ""
    source: str = ""
    metric: int = 0


@dataclass
class PathChoice:
    source_ip: str = ""
    interface: str = ""
    portal_ip: str = ""
    fake_ip: bool = False
    reachable: bool = False
    lines: list[str] = field(default_factory=list)
    remedies: str = ""


ConnectFunc = Callable[[str, str, int], bool]


def is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def is_fake_ip(value: str) -> bool:
    try:
        return ipaddress.ip_address(value) in FAKE_IP_NETWORK
    except ValueError:
        return False


def tool_label(name: str, description: str = "", driver: str = "") -> str:
    """远程 / 组网工具的显示名。对不上就返回空字符串。"""
    if _META_NAME.match((name or "").strip()):
        return "mihomo"
    blob = " ".join(part for part in (name, description, driver) if part)
    for pattern, label in _TOOL_RULES:
        if pattern.search(blob):
            return label
    return ""


def classify_adapter(name: str, description: str = "", driver: str = "") -> str:
    blob = " ".join(part for part in (name, description, driver) if part).lower()
    if name.lower() in {"lo", "loopback"} or "loopback" in blob or "回环" in blob:
        return "loopback"
    if _META_NAME.match(name.strip()):
        return "virtual"
    if _VIRTUAL.search(blob):
        return "virtual"
    if _PHYSICAL.match(name.strip()):
        return "physical"
    if any(word in blob for word in ("ethernet", "wi-fi", "wifi", "无线", "以太网")):
        return "physical"
    return "unknown"


def _field(line: str, key: str) -> str:
    parts = line.split()
    if key not in parts:
        return ""
    index = parts.index(key)
    if index + 1 >= len(parts):
        return ""
    return parts[index + 1]


def parse_ip_route(text: str) -> list[Route]:
    routes: list[Route] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        prefix = 0
        destination = ""
        if line.startswith("default"):
            destination, prefix = "0.0.0.0", 0
        else:
            head = line.split()[0]
            if "/" in head:
                try:
                    network = ipaddress.ip_network(head, strict=False)
                except ValueError:
                    continue
                destination, prefix = str(network.network_address), network.prefixlen
            elif is_ip(head):
                destination, prefix = head, 32
            else:
                continue
        metric_text = _field(line, "metric")
        routes.append(Route(
            destination=destination,
            prefix=prefix,
            gateway=_field(line, "via"),
            interface=_field(line, "dev"),
            source=_field(line, "src"),
            metric=int(metric_text) if metric_text.isdigit() else 0,
        ))
    return routes


def parse_ip_addr(text: str) -> list[Adapter]:
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        match = re.search(r"^\d+:\s+(\S+).*?\binet\s+(\d+\.\d+\.\d+\.\d+)", line.strip())
        if not match:
            match = re.search(r"^(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)", line.strip())
        if not match:
            continue
        name, address = match.group(1), match.group(2)
        if address.startswith("127."):
            continue
        found.setdefault(name, [])
        if address not in found[name]:
            found[name].append(address)
    return [
        Adapter(name, tuple(addresses), classify_adapter(name))
        for name, addresses in found.items()
    ]


def _adapter_title(line: str) -> str:
    title = line[:-1].strip() if line.endswith(":") else line.strip()
    if "适配器" in title:
        return title.split("适配器", 1)[1].strip()
    match = re.split(r"\sadapter\s", title, maxsplit=1, flags=re.IGNORECASE)
    if len(match) > 1:
        return match[-1].strip()
    return title


def parse_ipconfig(text: str) -> list[Adapter]:
    adapters: list[Adapter] = []
    name = ""
    description = ""
    addresses: list[str] = []
    dns: list[str] = []

    def flush() -> None:
        nonlocal name, description, addresses, dns
        if not name:
            return
        adapters.append(Adapter(
            name,
            tuple(addresses),
            classify_adapter(name, description),
            description,
            tuple(dns),
        ))
        name = ""
        description = ""
        addresses = []
        dns = []

    for raw in text.splitlines():
        line = raw.rstrip()
        if line and not line.startswith((" ", "\t")) and line.endswith(":"):
            flush()
            title = _adapter_title(line)
            if title.lower() in {"windows ip configuration", "windows ip 配置"}:
                continue
            name = title
            continue
        if not name:
            continue
        lower = line.lower()
        if "description" in lower or "描述" in line:
            description = line.split(":", 1)[-1].strip()
        elif "ipv4" in lower or "ip address" in lower or "ipv4 地址" in line or "ip 地址" in line:
            found = _IPV4.search(line)
            if found and not found.group(0).startswith("169.254."):
                addresses.append(found.group(0))
        elif "dns server" in lower or "dns 服务器" in lower:
            found = _IPV4.findall(line)
            dns.extend(found)
    flush()
    return adapters


def parse_route_print(text: str) -> list[Route]:
    routes: list[Route] = []
    for raw in text.splitlines():
        parts = raw.split()
        if len(parts) < 5 or not is_ip(parts[0]) or not is_ip(parts[1]):
            continue
        destination, mask, gateway, interface, metric = parts[:5]
        try:
            prefix = ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen
        except ValueError:
            continue
        source = interface if is_ip(interface) else ""
        on_link = gateway.lower() == "on-link" or gateway == "在链路上"
        routes.append(Route(
            destination=destination,
            prefix=prefix,
            gateway="" if on_link else gateway,
            interface=interface,
            source=source,
            metric=int(metric) if metric.isdigit() else 0,
        ))
    return routes


def parse_netstat_rn(text: str) -> list[Route]:
    """BSD / macOS `netstat -rn`。Windows 请用 route print。"""
    routes: list[Route] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("Internet", "Destination", "Routing")):
            continue
        if ":" in line.split()[0]:
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        destination, gateway, _flags, interface = parts[0], parts[1], parts[2], parts[3]
        if destination == "default":
            network = "0.0.0.0"
            prefix = 0
        elif "/" in destination:
            try:
                parsed = ipaddress.ip_network(destination, strict=False)
            except ValueError:
                continue
            network, prefix = str(parsed.network_address), parsed.prefixlen
        elif is_ip(destination):
            network, prefix = destination, 32
        else:
            continue
        routes.append(Route(
            destination=network,
            prefix=prefix,
            gateway="" if gateway.startswith("link") else gateway,
            interface=interface,
            source="",
            metric=0,
        ))
    return routes


def parse_ifconfig(text: str) -> list[Adapter]:
    current = ""
    found: dict[str, list[str]] = {}
    for raw in text.splitlines():
        match = re.match(r"^([A-Za-z0-9]+):", raw)
        if match:
            current = match.group(1)
            found.setdefault(current, [])
            continue
        if not current:
            continue
        inet = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)", raw)
        if inet and not inet.group(1).startswith("127."):
            found[current].append(inet.group(1))
    return [
        Adapter(name, tuple(addresses), classify_adapter(name))
        for name, addresses in found.items()
        if addresses
    ]


def parse_winhttp(text: str) -> tuple[bool | None, str]:
    if not text.strip():
        return None, ""
    lowered = text.lower()
    if "direct access" in lowered or "直接访问" in text:
        return False, "WinHTTP 未设置代理"
    if "proxy server" in lowered or "代理服务器" in text:
        for line in text.splitlines():
            lowered_line = line.lower()
            if "proxy server" in lowered_line or "代理服务器" in line:
                value = line.split(":", 1)[-1].strip()
                return True, "WinHTTP " + value
        return True, "WinHTTP 已设置代理"
    return None, ""


def parse_scutil_proxy(text: str) -> tuple[bool | None, str]:
    if not text.strip():
        return None, ""
    enabled = False
    for key in ("HTTPEnable", "HTTPSEnable", "ProxyAutoConfigEnable", "SOCKSEnable"):
        if re.search(rf"{key}\s*:\s*1\b", text):
            enabled = True
    if enabled:
        return True, "macOS 系统代理已开启"
    if "Enable" in text:
        return False, "macOS 系统代理未开启"
    return None, ""


def parse_gsettings_proxy(text: str) -> tuple[bool | None, str]:
    value = text.strip().strip("'\"")
    if not value:
        return None, ""
    if value == "none":
        return False, "Linux 系统代理关闭"
    if value in {"manual", "auto"}:
        return True, f"Linux 系统代理模式为 {value}"
    return None, ""


def best_route(routes: list[Route], destination: str) -> Route | None:
    if not destination or not is_ip(destination):
        return None
    target = ipaddress.ip_address(destination)
    winner: Route | None = None
    for route in routes:
        try:
            network = ipaddress.ip_network(f"{route.destination}/{route.prefix}", strict=False)
        except ValueError:
            continue
        if target not in network:
            continue
        if winner is None or route.prefix > winner.prefix or (
            route.prefix == winner.prefix and route.metric < winner.metric
        ):
            winner = route
    return winner


def match_adapter(adapters: list[Adapter], route: Route | None) -> Adapter | None:
    if route is None:
        return None
    for adapter in adapters:
        if route.interface == adapter.name or route.source == adapter.name:
            return adapter
        if route.source in adapter.ipv4 or route.interface in adapter.ipv4:
            return adapter
    return None


def _adapter_label(adapter: Adapter) -> str:
    address = adapter.ipv4[0] if adapter.ipv4 else "无 IPv4"
    return f"{adapter.name}（{address}）"


def looks_like_singbox(adapter: Adapter) -> bool:
    """mihomo 的默认网卡名是 Meta，那不是 sing-box 的 strict_route。"""
    if _META_NAME.match(adapter.name.strip()):
        return False
    return _SINGBOX.search(f"{adapter.name} {adapter.description}") is not None


def strict_route_advice(portal_ip: str) -> str:
    target = portal_ip or "门户地址"
    return (
        "从物理网卡源地址发出的连接仍然失败。通往门户的路由在 sing-box 的 TUN 上。"
        "sing-box 开了 strict_route 时，会丢掉没有从 TUN 出去的包，源地址绑定也会被拦下。\n"
        "校园网守护不会改 sing-box 或 mihomo。要放行的话，自己复制下面两套里的一套。\n"
        "\n"
        "sing-box，写在 tun inbound 里:\n"
        '  route_exclude_address: ["172.16.0.0/12","10.0.0.0/8"]\n'
        "再加一条路由规则，ip_cidr 走 direct:\n"
        '  {"ip_cidr":["172.16.0.0/12","10.0.0.0/8"],"outbound":"direct"}\n'
        "\n"
        "mihomo / Clash 的 tun.route-exclude-address:\n"
        "  - 172.16.0.0/12\n"
        "  - 10.0.0.0/8\n"
        "规则最前面:\n"
        f"  - IP-CIDR,{target}/32,DIRECT,no-resolve\n"
        "  - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve\n"
        "  - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve"
    )


def remedy_text(portal_host: str, portal_ip: str) -> str:
    target = portal_ip or portal_host or "门户地址"
    host_line = ""
    if portal_host and not is_ip(portal_host):
        host_line = f"\nfake-ip-filter:\n  - '+.{portal_host}'\n"
    return (
        "下面这些命令和规则会改系统网络或代理。校园网守护不会执行它们。"
        "确认要改的时候，再自己复制。\n"
        "\n"
        "Clash / mihomo 写在规则最前面:\n"
        f"  - IP-CIDR,{target}/32,DIRECT,no-resolve\n"
        "  - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve\n"
        "  - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve\n"
        "  - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve\n"
        "  - IP-CIDR,198.18.0.0/15,DIRECT,no-resolve\n"
        f"{host_line}"
        "\n"
        "Windows 只查看:\n"
        "  route print\n"
        "  ipconfig /all\n"
        "  netsh winhttp show proxy\n"
        "Windows 确认后才清除 WinHTTP 代理:\n"
        "  netsh winhttp reset proxy\n"
        "\n"
        "macOS 只查看:\n"
        f"  route -n get {target}\n"
        "  scutil --proxy\n"
        "\n"
        "Ubuntu 只查看:\n"
        f"  ip route get {target}\n"
        "  env | grep -i proxy || true"
    )


_WIFI_NAME = re.compile(r"wlan|wi-?fi|无线", re.IGNORECASE)
_CABLE_NAME = re.compile(r"以太网|ethernet|^eth\d*$|^en\d*$|^eno|^ens|^enp|^em\d*$", re.IGNORECASE)
def _link_kind(name: str) -> str:
    if _WIFI_NAME.search(name):
        return "wifi"
    if _CABLE_NAME.search(name):
        return "cable"
    return "other"


def _link_phrase(name: str) -> str:
    kind = _link_kind(name)
    if kind == "wifi":
        return f"Wi-Fi（{name}）"
    if kind == "cable":
        return f"网线（{name}）"
    return f"「{name}」"


def _from_link(name: str) -> str:
    phrase = _link_phrase(name)
    if _link_kind(name) == "cable":
        return f"从{phrase}"
    return f"从 {phrase}"


def _plain_virtual_name(adapter: Adapter) -> str:
    label = tool_label(adapter.name, adapter.description)
    if label:
        return label
    if looks_like_singbox(adapter):
        return "sing-box"
    if _META_NAME.match(adapter.name.strip()):
        return "mihomo"
    blob = f"{adapter.name} {adapter.description}".lower()
    if "vmware" in blob or "vmnet" in adapter.name.lower():
        return "VMware"
    if "virtualbox" in blob or "vbox" in blob:
        return "VirtualBox"
    if "hyper-v" in blob or "vethernet" in blob:
        return "Hyper-V"
    return adapter.name


def _proxy_is_on(note: str) -> bool:
    if not note:
        return False
    if any(word in note for word in ("未设置", "未开启", "关闭", "直接访问", "Direct access")):
        return False
    return any(word in note for word in ("已设置", "已开启", "模式为"))


def _unique(items: list[str]) -> list[str]:
    found: list[str] = []
    for item in items:
        if item and item not in found:
            found.append(item)
    return found


def _with_plain_summary(technical: list[str], headline: str, notes: list[str]) -> list[str]:
    """结论和最多三条大白话在前，原来的诊断整段挪到「技术细节」后面。"""
    kept = [note for note in notes if note.strip()][:3]
    presented = [headline, ""]
    presented.extend(kept)
    if kept:
        presented.append("")
    presented.append("技术细节")
    presented.extend(technical)
    return presented


def _ok_summary(adapter: Adapter, virtual: list[Adapter], proxy_note: str) -> tuple[str, list[str]]:
    labels = _unique([tool_label(item.name, item.description) for item in virtual])
    if labels:
        tail = "、".join(labels) + " 的虚拟网卡没有挡路"
    else:
        tail = "代理和虚拟网卡没有挡路"
    kind = _link_kind(adapter.name)
    if kind == "wifi":
        headline = f"✅ 一切正常：登录走 Wi-Fi，{tail}"
    elif kind == "cable":
        headline = f"✅ 一切正常：登录走网线，{tail}"
    else:
        headline = f"✅ 一切正常：登录从「{adapter.name}」发出，{tail}"
    notes = [f"登录{_from_link(adapter.name)}发出。"]
    if virtual:
        names = "、".join(_unique([_plain_virtual_name(item) for item in virtual]))
        notes.append(f"电脑上的 {names} 没有挡住登录页。")
    if _proxy_is_on(proxy_note):
        notes.append("系统代理开着，这次登录没有用它。")
    elif len(notes) == 1:
        notes.append("能打开登录页。")
    return headline, notes


def _singbox_summary(physical: list[Adapter]) -> tuple[str, list[str]]:
    if physical:
        opened = f"{_link_phrase(physical[0].name)}是连着的，但 sing-box 把去登录页的连接丢掉了。"
    else:
        opened = "sing-box 把去登录页的连接丢掉了。"
    return (
        "❌ sing-box 的 TUN 把登录页拦了，按下面两步做",
        [
            opened,
            "第一步：打开你的代理软件，把「技术细节」里对应的配置贴进去，让校园网地址直接连接。",
            "第二步：保存后再验证一次。程序不会替你改配置。",
        ],
    )


def _fake_literal_summary() -> tuple[str, list[str]]:
    return (
        "❌ 填写的地址不是学校的登录页",
        [
            "这个地址是代理用的假地址，不能拿来登录。",
            "请改成学校登录页的真实数字地址。",
        ],
    )


def _fake_dns_summary() -> tuple[str, list[str]]:
    return (
        "❌ 登录页的网址被代理换掉了",
        [
            "电脑把这个网址换成了代理用的假地址，不是学校的服务器。",
            "请在代理里把这个网址设成直接连接，或改填登录页的数字地址。",
            "程序不会替你改代理。",
        ],
    )


def _unresolved_summary() -> tuple[str, list[str]]:
    return (
        "❌ 找不到登录页的地址",
        [
            "填写的网址没有得到可用的地址。",
            "请检查网线或 Wi-Fi，或改填登录页的数字地址。",
        ],
    )


def _no_nic_summary() -> tuple[str, list[str]]:
    return (
        "❌ 没有找到能上网的网卡",
        [
            "程序只从校园网的网线或 Wi-Fi 登录。",
            "虚拟网卡和代理不能用来登录。",
            "请先连上校园网。程序不会改电脑的网络设置。",
        ],
    )


def _portal_down_summary(physical: list[Adapter], proxy_note: str, fake_ip: bool) -> tuple[str, list[str]]:
    if physical:
        tried = f"已经试过{_from_link(physical[0].name)}连接，登录页没有回应。"
    else:
        tried = "登录页没有回应。"
    notes = [tried, "请确认平时能打开校园网登录页。"]
    if _proxy_is_on(proxy_note):
        notes.append("系统代理开着，先关掉再试。程序不会替你改。")
    elif fake_ip:
        notes.append("代理可能把网址换成了假地址。可以改填登录页的数字地址。")
    else:
        notes.append("如果开了代理或游戏加速器，先暂停后再试。程序不会替你改。")
    return "❌ 连不上登录页", notes


def _present_lines(
    technical: list[str],
    *,
    chosen: tuple[Adapter, str] | None,
    blocked_by_singbox: bool,
    fake_ip: bool,
    portal_ip: str,
    portal_host: str,
    adapters: list[Adapter],
    proxy_note: str,
) -> list[str]:
    physical = [adapter for adapter in adapters if adapter.kind == "physical" and adapter.ipv4]
    virtual = [adapter for adapter in adapters if adapter.kind == "virtual"]
    if chosen is not None:
        headline, notes = _ok_summary(chosen[0], virtual, proxy_note)
    elif blocked_by_singbox:
        headline, notes = _singbox_summary(physical)
    elif not portal_ip and is_ip(portal_host) and is_fake_ip(portal_host):
        headline, notes = _fake_literal_summary()
    elif not portal_ip and fake_ip:
        headline, notes = _fake_dns_summary()
    elif not portal_ip:
        headline, notes = _unresolved_summary()
    elif not physical:
        headline, notes = _no_nic_summary()
    else:
        headline, notes = _portal_down_summary(physical, proxy_note, fake_ip)
    return _with_plain_summary(technical, headline, notes)


def choose_path(
    *,
    adapters: list[Adapter],
    routes: list[Route],
    portal_host: str,
    resolved: list[str] | None = None,
    connect: ConnectFunc | None = None,
    port: int = 80,
    proxy_note: str = "",
) -> PathChoice:
    """挑一块能连上门户的物理网卡。虚拟网卡的地址不会当作 wlanuserip。"""
    resolved = list(resolved or [])
    lines: list[str] = []
    fake_answers = [ip for ip in resolved if is_fake_ip(ip)]
    real_answers = [ip for ip in resolved if not is_fake_ip(ip)]
    fake_ip = False
    portal_ip = ""

    if is_ip(portal_host):
        portal_ip = portal_host
        if is_fake_ip(portal_ip):
            fake_ip = True
            lines.append(f"填写的门户 {portal_ip} 落在 fake-ip 网段 198.18.0.0/15，不能当作真实门户。")
            portal_ip = ""
        else:
            lines.append(f"门户使用数字地址 {portal_ip}，登录不会再解析它的域名。")
    elif real_answers:
        portal_ip = real_answers[0]
        lines.append(f"门户域名 {portal_host} 解析到 {portal_ip}。")
    elif fake_answers:
        fake_ip = True
        lines.append(
            f"门户域名 {portal_host} 被解析到 fake-ip {fake_answers[0]}。"
            "这是 TUN 的 DNS 劫持，不是门户地址。"
        )
    else:
        lines.append(f"没有解析到门户 {portal_host}。")

    dns_servers = [ip for adapter in adapters for ip in adapter.dns]
    fake_dns = [ip for ip in dns_servers if is_fake_ip(ip)]
    if fake_dns:
        fake_ip = True
        lines.append(f"有 DNS 服务器落在 fake-ip 网段：{', '.join(fake_dns)}。探测域名可能被劫持。")

    route = best_route(routes, portal_ip) if portal_ip else None
    route_adapter = match_adapter(adapters, route)
    on_path: list[str] = []
    if route and route_adapter:
        if route_adapter.kind == "virtual":
            on_path.append(route_adapter.name)
            lines.append(
                f"到 {portal_ip} 的路由经过虚拟网卡 {route_adapter.name}"
                f"（下一跳 {route.gateway or '无'}，接口地址 {route.source or route.interface}）。"
            )
        else:
            lines.append(
                f"到 {portal_ip} 的路由走 {route_adapter.name}"
                f"（{route.source or route.interface or '未记录地址'}）。"
            )
    elif portal_ip:
        lines.append(f"路由表里没有到 {portal_ip} 的明确记录。")

    virtual = [adapter for adapter in adapters if adapter.kind == "virtual"]
    idle = [adapter.name for adapter in virtual if adapter.name not in on_path]
    if idle:
        lines.append("这些虚拟网卡不在通往门户的路由上：" + "、".join(idle) + "。")
    vmware = [
        adapter for adapter in virtual
        if "vmware" in f"{adapter.name} {adapter.description}".lower() or "vmnet" in adapter.name.lower()
    ]
    if vmware:
        lines.append(
            "不会用 VMware 或其他虚拟网卡的地址做 wlanuserip："
            + "、".join(_adapter_label(adapter) for adapter in vmware)
            + "。"
        )

    if proxy_note:
        lines.append(proxy_note)

    chosen: tuple[Adapter, str] | None = None
    if portal_ip and connect is not None:
        candidates: list[tuple[Adapter, str]] = []
        if route_adapter and route_adapter.kind == "physical":
            for address in route_adapter.ipv4:
                candidates.append((route_adapter, address))
            if route and route.source and route.source not in route_adapter.ipv4 and is_ip(route.source):
                candidates.append((route_adapter, route.source))
        for adapter in adapters:
            if adapter.kind != "physical":
                continue
            for address in adapter.ipv4:
                if (adapter, address) not in candidates:
                    candidates.append((adapter, address))
        attempted = False
        for adapter, address in candidates:
            attempted = True
            reached = False
            try:
                reached = bool(connect(address, portal_ip, port))
            except OSError:
                reached = False
            if reached:
                chosen = (adapter, address)
                break
            lines.append(f"从 {adapter.name} 的 {address} 连接门户 {portal_ip} 失败。")
    else:
        attempted = False

    blocked_by_singbox = bool(
        attempted and chosen is None and route_adapter is not None and looks_like_singbox(route_adapter)
    )
    remedies = remedy_text(portal_host, portal_ip)
    if blocked_by_singbox:
        remedies = strict_route_advice(portal_ip) + "\n\n" + remedies
    if chosen:
        lines.insert(0, f"登录将从 {chosen[0].name} 的地址 {chosen[1]} 发出。")
        if on_path:
            lines.append(
                "系统默认路由仍指向虚拟网卡。这次是从物理网卡的地址发起连接；"
                "如果门户随后仍拒绝，再看认证结果，而不是先改系统设置。"
            )
        return PathChoice(
            source_ip=chosen[1],
            interface=chosen[0].name,
            portal_ip=portal_ip,
            fake_ip=fake_ip,
            reachable=True,
            lines=_present_lines(
                lines,
                chosen=chosen,
                blocked_by_singbox=False,
                fake_ip=fake_ip,
                portal_ip=portal_ip,
                portal_host=portal_host,
                adapters=adapters,
                proxy_note=proxy_note,
            ),
            remedies=remedies,
        )

    lines.append("没有一块物理网卡能连上门户。程序不会修改系统路由、DNS 或代理。")
    lines.append(remedies)
    return PathChoice(
        portal_ip=portal_ip,
        fake_ip=fake_ip,
        reachable=False,
        lines=_present_lines(
            lines,
            chosen=None,
            blocked_by_singbox=blocked_by_singbox,
            fake_ip=fake_ip,
            portal_ip=portal_ip,
            portal_host=portal_host,
            adapters=adapters,
            proxy_note=proxy_note,
        ),
        remedies=remedies,
    )


def tcp_connect(source_ip: str, destination: str, port: int, timeout: float = 2.0) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.bind((source_ip, 0))
        sock.connect((destination, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def oem_code_page() -> int | None:
    """管道里的 ipconfig / route 使用 OEM 代码页，不是控制台代码页。"""
    if not sys_platform_is_windows():
        return None
    try:
        import ctypes

        return int(ctypes.windll.kernel32.GetOEMCP())
    except (AttributeError, OSError, ValueError):
        return None


def sys_platform_is_windows() -> bool:
    import sys

    return sys.platform.startswith("win")


def decode_console_bytes(raw: bytes, code_page: int | None = None) -> str:
    """按 locale / OEM 代码页解码。cp936 不能先按 UTF-8 替换。"""
    if not raw:
        return ""
    if code_page == 936:
        return raw.decode("cp936", errors="replace")
    if code_page == 65001:
        return raw.decode("utf-8", errors="replace")
    if code_page:
        try:
            return raw.decode(f"cp{code_page}", errors="replace")
        except LookupError:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def _run(command: list[str], timeout: float = 3) -> str:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    raw = completed.stdout or b""
    if completed.stderr:
        raw = raw + b"\n" + completed.stderr
    return decode_console_bytes(raw, oem_code_page())


def system_resolve(host: str) -> list[str]:
    if is_ip(host):
        return [host]
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror:
        return []
    found: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in found:
            found.append(address)
    return found


def dns_query_a(name: str, server: str, timeout: float = 1.0, source_ip: str | None = None) -> list[str]:
    """向指定 DNS 要 A 记录。用来绕开 TUN 的 fake-ip 解析。"""
    query = _dns_query(name)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        if source_ip:
            sock.bind((source_ip, 0))
        sock.sendto(query, (server, 53))
        payload, _peer = sock.recvfrom(2048)
    finally:
        sock.close()
    return _dns_answers(payload)


def _dns_query(name: str) -> bytes:
    header = b"\x13\x37\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    labels = b"".join(bytes([len(part)]) + part.encode("ascii") for part in name.strip(".").split("."))
    return header + labels + b"\x00\x00\x01\x00\x01"


def _dns_answers(payload: bytes) -> list[str]:
    if len(payload) < 12:
        return []
    offset = 12
    questions = int.from_bytes(payload[4:6], "big")
    answers = int.from_bytes(payload[6:8], "big")
    for _ in range(questions):
        offset = _skip_name(payload, offset)
        offset += 4
    found: list[str] = []
    for _ in range(answers):
        offset = _skip_name(payload, offset)
        if offset + 10 > len(payload):
            break
        rtype = int.from_bytes(payload[offset:offset + 2], "big")
        length = int.from_bytes(payload[offset + 8:offset + 10], "big")
        start = offset + 10
        if rtype == 1 and length == 4 and start + 4 <= len(payload):
            found.append(".".join(str(part) for part in payload[start:start + 4]))
        offset = start + length
    return found


def _skip_name(payload: bytes, offset: int) -> int:
    while offset < len(payload):
        length = payload[offset]
        if length == 0:
            return offset + 1
        if length & 0xC0 == 0xC0:
            return offset + 2
        offset += 1 + length
    return offset


def resolve_outside_fake_ip(host: str, source_ip: str | None = None) -> tuple[list[str], bool]:
    """返回地址列表，以及是否看见了 fake-ip。"""
    if is_ip(host):
        return [host], is_fake_ip(host)
    system = system_resolve(host)
    fake = any(is_fake_ip(ip) for ip in system)
    real = [ip for ip in system if not is_fake_ip(ip)]
    if real and not fake:
        return real, False
    for server in ("223.5.5.5", "119.29.29.29"):
        try:
            answers = dns_query_a(host, server, source_ip=source_ip)
        except OSError:
            continue
        direct = [ip for ip in answers if not is_fake_ip(ip)]
        if direct:
            return direct, fake or any(is_fake_ip(ip) for ip in answers)
        fake = fake or any(is_fake_ip(ip) for ip in answers)
    if real:
        return real, fake
    return system, fake or bool(system)


def _proxy_note(system_name: str, runner: Callable[[list[str]], str]) -> str:
    notes: list[str] = []
    if system_name == "windows":
        enabled, detail = parse_winhttp(runner(["netsh", "winhttp", "show", "proxy"]))
        if enabled is True:
            notes.append(detail or "WinHTTP 已设置代理")
        elif enabled is False:
            notes.append(detail)
    elif system_name == "darwin":
        enabled, detail = parse_scutil_proxy(runner(["scutil", "--proxy"]))
        if detail:
            notes.append(detail)
    else:
        enabled, detail = parse_gsettings_proxy(runner(["gsettings", "get", "org.gnome.system.proxy", "mode"]))
        if detail:
            notes.append(detail)
    return "。".join(notes)


def collect_tables(system_name: str, runner: Callable[[list[str]], str]) -> tuple[list[Adapter], list[Route]]:
    if system_name == "windows":
        return parse_ipconfig(runner(["ipconfig", "/all"])), parse_route_print(runner(["route", "print"]))
    if system_name == "darwin":
        adapters = parse_ifconfig(runner(["ifconfig"]))
        routes = parse_netstat_rn(runner(["netstat", "-rn"]))
        return adapters, routes
    adapters = parse_ip_addr(runner(["ip", "-4", "-o", "addr"]))
    routes = parse_ip_route(runner(["ip", "route"]))
    return adapters, routes


def collect_host_path(
    host: str,
    port: int = 80,
    *,
    system_name: str | None = None,
    runner: Callable[[list[str]], str] | None = None,
    connect: ConnectFunc | None = None,
    resolved: list[str] | None = None,
) -> PathChoice:
    import platform as platform_module

    system = (system_name or platform_module.system()).lower()
    if system.startswith("win"):
        system = "windows"
    elif system.startswith("darwin") or system == "mac":
        system = "darwin"
    else:
        system = "linux"
    run = runner or _run
    if resolved is None:
        addresses, _fake = resolve_outside_fake_ip(host)
        resolved = [] if is_ip(host) else addresses
    portal_hint = host if is_ip(host) else (resolved[0] if resolved else "")
    snapshot = None
    if runner is None and system == "windows":
        from campusnet_guard.winnet import read_windows_snapshot

        snapshot = read_windows_snapshot(portal_hint or None)
    if snapshot is not None:
        adapters, routes = snapshot
    else:
        adapters, routes = collect_tables(system, run)
    probe = connect if connect is not None else tcp_connect
    return choose_path(
        adapters=adapters,
        routes=routes,
        portal_host=host,
        resolved=resolved,
        connect=probe,
        port=port,
        proxy_note=_proxy_note(system, run),
    )


def format_path(choice: PathChoice) -> list[str]:
    return list(choice.lines)
