"""远程 / 组网工具的虚拟网卡不能当登录源地址。

夹具用中文 FriendlyName。识别靠 IfType、描述和驱动名，不靠 ipconfig 标题。
"""

import sys
from unittest import TestCase
from unittest.mock import patch

from campusnet_guard.eportal.query import QueryError, validate_query
from campusnet_guard.netpath import (
    Adapter,
    Route,
    choose_path,
    classify_adapter,
    parse_ifconfig,
    parse_ip_addr,
    parse_ip_route,
    tool_label,
)
from campusnet_guard.winnet import (
    IF_TYPE_ETHERNET,
    IF_TYPE_PPP,
    IF_TYPE_PROP_VIRTUAL,
    IF_TYPE_TUNNEL,
    _NET_CLASS,
    _driver_for_guid,
    kind_for_nic,
)

PORTAL = "172.16.54.18"

# FriendlyName 可以是中文，甚至长得像第二块网线。描述或驱动名必须仍能认出工具。
TOOLS = (
    ("ToDesk虚拟网卡", "ToDesk Virtual Adapter", "", "ToDesk"),
    ("向日葵虚拟网卡", "Sunlogin Virtual Adapter", "", "向日葵"),
    ("ZeroTier虚拟网卡", "ZeroTier One Virtual Port", "", "ZeroTier"),
    ("Tailscale隧道", "Tailscale Tunnel", "wintun", "Tailscale"),
    ("蒲公英虚拟网卡", "Oray PgyVPN Adapter", "oraypgy", "蒲公英"),
    ("Radmin虚拟网卡", "Radmin VPN Ethernet Adapter", "", "Radmin VPN"),
    ("Hamachi虚拟网卡", "LogMeIn Hamachi Virtual Ethernet Adapter", "", "Hamachi"),
    ("WireGuard隧道", "WireGuard Tunnel", "wireguard", "WireGuard"),
    ("以太网 2", "TAP-Windows Adapter V9", "", "OpenVPN"),
    ("以太网 4", "Remote NDIS", "tap0901", "OpenVPN"),
    ("以太网 3", "Data Channel Offload", "ovpn-dco", "OpenVPN"),
    ("Parsec虚拟网卡", "Parsec Virtual Adapter", "", "Parsec"),
    ("RustDesk虚拟网卡", "RustDesk Virtual Adapter", "wintun", "RustDesk"),
    ("AnyDesk虚拟网卡", "AnyDesk VPN Adapter", "", "AnyDesk"),
    ("TeamViewer虚拟网卡", "TeamViewer VPN Adapter", "", "TeamViewer"),
    ("迅游加速网卡", "xunyou", "", "迅游"),
    ("奇游加速网卡", "qiyou", "", "奇游"),
    ("雷神加速网卡", "leigod", "", "雷神"),
    ("网易UU加速网卡", "UU加速器", "", "UU加速器"),
    ("腾讯加速网卡", "腾讯加速器", "", "腾讯加速器"),
    ("GamePP虚拟网卡", "GamePP Virtual Adapter", "", "GamePP"),
    ("海豚加速网卡", "海豚加速器", "", "海豚加速器"),
    ("GearUP虚拟网卡", "GearUP Virtual Adapter", "", "GearUP"),
    ("ExitLag虚拟网卡", "ExitLag Virtual Adapter", "", "ExitLag"),
    ("NoPing虚拟网卡", "NoPing Virtual Adapter", "", "NoPing"),
    ("WTFast虚拟网卡", "WTFast Virtual Adapter", "", "WTFast"),
    ("Mudfish虚拟网卡", "Mudfish Virtual Adapter", "", "Mudfish"),
    ("Pingzapper虚拟网卡", "Pingzapper Virtual Adapter", "", "Pingzapper"),
)

LINUX_NAMES = (
    ("tailscale0", "virtual", "Tailscale"),
    ("wg0", "virtual", "WireGuard"),
    ("ham0", "virtual", "Hamachi"),
    ("ztr2aa6c5d3", "virtual", "ZeroTier"),
    ("todesk", "virtual", "ToDesk"),
    ("sunlogin", "virtual", "向日葵"),
    ("utun4", "virtual", ""),
    ("en0", "physical", ""),
    ("enp3s0", "physical", ""),
    ("wlan0", "physical", ""),
)


def _merged(description: str, driver: str) -> str:
    text = description.strip()
    for piece in driver.split():
        if piece and piece.lower() not in text.lower():
            text = f"{text} {piece}".strip()
    return text


def _nic(name: str, description: str, address: str, driver: str = "", if_type: int = IF_TYPE_ETHERNET) -> Adapter:
    kind = kind_for_nic(
        name,
        description,
        if_type,
        has_address=True,
        has_gateway=True,
        oper_up=True,
        driver=driver,
    )
    return Adapter(name, (address,), kind, _merged(description, driver))


class _RegKey:
    def __init__(self, values=None, children=None):
        self.values = values or {}
        self.children = children or {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestEachRemoteTool(TestCase):
    def test_chinese_friendly_name_is_still_virtual(self):
        for friendly, description, driver, label in TOOLS:
            with self.subTest(tool=label, name=friendly, driver=driver or description):
                kind = kind_for_nic(
                    friendly,
                    description,
                    IF_TYPE_ETHERNET,
                    has_address=True,
                    has_gateway=True,
                    oper_up=True,
                    driver=driver,
                )
                self.assertEqual(kind, "virtual")
                self.assertEqual(tool_label(friendly, description, driver), label)
                self.assertEqual(tool_label(friendly, _merged(description, driver)), label)
                self.assertNotEqual(kind, "physical")

    def test_unknown_iftype_defaults_to_virtual(self):
        self.assertEqual(
            kind_for_nic(
                "以太网", "Realtek PCIe GbE", 144,
                has_address=True, has_gateway=True, oper_up=True,
            ),
            "virtual",
        )
        for if_type in (IF_TYPE_PPP, IF_TYPE_PROP_VIRTUAL, IF_TYPE_TUNNEL):
            with self.subTest(if_type=if_type):
                self.assertEqual(
                    kind_for_nic(
                        "本地连接", "WAN Miniport", if_type,
                        has_address=True, has_gateway=True, oper_up=True,
                    ),
                    "virtual",
                )

    def test_second_real_ethernet_stays_physical(self):
        self.assertEqual(
            kind_for_nic(
                "以太网 2", "Realtek PCIe GbE Family Controller #2", IF_TYPE_ETHERNET,
                has_address=True, has_gateway=True, oper_up=True,
            ),
            "physical",
        )
        self.assertEqual(tool_label("以太网 2", "Realtek PCIe GbE Family Controller #2"), "")

    def test_bare_oray_is_not_sunlogin_or_pgy(self):
        self.assertEqual(tool_label("以太网", "Oray"), "")
        self.assertEqual(classify_adapter("以太网", "Oray"), "physical")

    def test_linux_and_mac_interface_names_use_the_same_rules(self):
        for name, kind, label in LINUX_NAMES:
            with self.subTest(name=name):
                self.assertEqual(classify_adapter(name), kind)
                self.assertEqual(tool_label(name), label)


class TestToolOwnsTheRoute(TestCase):
    def test_default_split_and_campus_routes_still_use_the_cable(self):
        cable = _nic("以太网", "Realtek PCIe GbE Family Controller", "10.1.2.15")
        todesk = _nic("ToDesk虚拟网卡", "ToDesk Virtual Adapter", "172.28.0.8")
        zerotier = _nic("ZeroTier虚拟网卡", "ZeroTier One Virtual Port", "10.147.17.20")
        self.assertEqual(cable.kind, "physical")
        self.assertEqual(todesk.kind, "virtual")
        self.assertEqual(zerotier.kind, "virtual")
        routes = [
            Route("0.0.0.0", 0, "172.28.0.1", todesk.name, "172.28.0.8", 0),
            Route("0.0.0.0", 1, "172.28.0.1", todesk.name, "172.28.0.8", 0),
            Route("128.0.0.0", 1, "172.28.0.1", todesk.name, "172.28.0.8", 0),
            Route("172.16.0.0", 12, "172.28.0.1", todesk.name, "172.28.0.8", 0),
            Route("10.0.0.0", 8, "10.147.17.1", zerotier.name, "10.147.17.20", 0),
            Route("0.0.0.0", 0, "10.1.2.1", cable.name, "10.1.2.15", 25),
        ]
        seen: list[str] = []

        def connect(source, _dest, _port):
            seen.append(source)
            return source == "10.1.2.15"

        choice = choose_path(
            adapters=[cable, todesk, zerotier],
            routes=routes,
            portal_host=PORTAL,
            connect=connect,
        )
        text = "\n".join(choice.lines)
        self.assertEqual(seen, ["10.1.2.15"])
        self.assertTrue(choice.reachable)
        self.assertEqual(choice.source_ip, "10.1.2.15")
        self.assertEqual(choice.interface, "以太网")
        self.assertNotIn(choice.source_ip, {todesk.ipv4[0], zerotier.ipv4[0]})
        self.assertTrue(
            text.startswith("✅ 一切正常：登录走网线，ToDesk、ZeroTier 的虚拟网卡没有挡路\n"),
            text,
        )
        detail = text.split("\n技术细节\n", 1)[1]
        self.assertIn("ToDesk虚拟网卡", detail)
        self.assertIn("172.28.0.1", detail)
        self.assertIn("ZeroTier虚拟网卡", detail)
        query = validate_query(f"wlanuserip={choice.source_ip}", local_ip=choice.source_ip)
        self.assertIn("10.1.2.15", query)
        with self.assertRaises(QueryError):
            validate_query("wlanuserip=172.28.0.8", local_ip=choice.source_ip)
        with self.assertRaises(QueryError):
            validate_query("wlanuserip=10.147.17.20", local_ip=choice.source_ip)

        seen.clear()
        ten = choose_path(
            adapters=[cable, todesk, zerotier],
            routes=routes,
            portal_host="10.8.8.8",
            connect=connect,
        )
        self.assertEqual(seen, ["10.1.2.15"])
        self.assertEqual(ten.source_ip, "10.1.2.15")
        self.assertEqual(ten.interface, "以太网")
        self.assertIn("ZeroTier虚拟网卡", "\n".join(ten.lines))

    def test_linux_tool_default_route_still_binds_the_physical_address(self):
        adapters = parse_ip_addr(
            "\n".join([
                "2: enp3s0    inet 10.1.2.15/24 brd 10.1.2.255 scope global enp3s0",
                "3: todesk    inet 172.28.0.8/24 scope global todesk",
                "4: tailscale0    inet 100.64.1.2/32 scope global tailscale0",
                "5: ham0    inet 25.1.1.2/8 scope global ham0",
            ])
        )
        routes = parse_ip_route(
            "\n".join([
                "default via 172.28.0.1 dev todesk metric 0",
                "172.16.0.0/12 via 172.28.0.1 dev todesk",
                "10.0.0.0/8 dev tailscale0 src 100.64.1.2",
                "default via 10.1.2.1 dev enp3s0 metric 100",
            ])
        )
        by_name = {adapter.name: adapter for adapter in adapters}
        self.assertEqual(by_name["enp3s0"].kind, "physical")
        self.assertEqual(by_name["todesk"].kind, "virtual")
        self.assertEqual(by_name["tailscale0"].kind, "virtual")
        self.assertEqual(by_name["ham0"].kind, "virtual")
        choice = choose_path(
            adapters=adapters,
            routes=routes,
            portal_host=PORTAL,
            connect=lambda source, _dest, _port: source == "10.1.2.15",
        )
        text = "\n".join(choice.lines)
        self.assertEqual(choice.source_ip, "10.1.2.15")
        self.assertEqual(choice.interface, "enp3s0")
        self.assertIn("ToDesk", text.split("\n", 1)[0])
        self.assertIn("Tailscale", text.split("\n", 1)[0])
        self.assertIn("Hamachi", text.split("\n", 1)[0])

    def test_mac_utun_does_not_replace_en0(self):
        adapters = parse_ifconfig(
            "\n".join([
                "en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500",
                "\tinet 10.1.2.15 netmask 0xffffff00 broadcast 10.1.2.255",
                "utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380",
                "\tinet 198.18.0.1 --> 198.18.0.1 netmask 0xffffffff",
            ])
        )
        by_name = {adapter.name: adapter for adapter in adapters}
        self.assertEqual(by_name["en0"].kind, "physical")
        self.assertEqual(by_name["utun4"].kind, "virtual")
        choice = choose_path(
            adapters=adapters,
            routes=[
                Route("0.0.0.0", 0, "198.18.0.2", "utun4", "", 0),
                Route("172.16.0.0", 12, "198.18.0.2", "utun4", "", 0),
                Route("0.0.0.0", 0, "10.1.2.1", "en0", "", 20),
            ],
            portal_host=PORTAL,
            connect=lambda source, _dest, _port: source == "10.1.2.15",
        )
        self.assertEqual(choice.source_ip, "10.1.2.15")
        self.assertEqual(choice.interface, "en0")


class TestDriverRegistry(TestCase):
    def test_non_windows_returns_no_driver_name(self):
        if sys.platform.startswith("win"):
            self.skipTest("这条只锁非 Windows")
        self.assertEqual(_driver_for_guid("{AABBCCDD-0000-0000-0000-000000000001}"), "")

    def test_component_id_is_read_only(self):
        guid = "{AABBCCDD-0000-0000-0000-000000000001}"
        root = _RegKey(children={
            "0007": _RegKey(values={
                "NetCfgInstanceId": guid.lower(),
                "ComponentId": "tap0901",
                "DriverDesc": "TAP-Windows Adapter V9",
            }),
            "Properties": _RegKey(),
        })

        class FakeWinreg:
            HKEY_LOCAL_MACHINE = "HKLM"

            def OpenKey(self, hive, path):
                if path == _NET_CLASS:
                    return root
                return root.children[path]

            def QueryInfoKey(self, key):
                return (len(key.children), 0, 0)

            def EnumKey(self, key, index):
                return list(key.children)[index]

            def QueryValueEx(self, key, name):
                if name not in key.values:
                    raise OSError(2)
                return key.values[name], 1

        with patch("campusnet_guard.winnet.sys.platform", "win32"), patch.dict(sys.modules, {"winreg": FakeWinreg()}):
            self.assertEqual(
                _driver_for_guid(guid),
                "tap0901 TAP-Windows Adapter V9",
            )
            self.assertEqual(_driver_for_guid("{missing}"), "")
