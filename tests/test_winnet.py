"""中文 Windows 的网卡文本用 cp936。Win32 结构按 64 位 ABI 对齐。"""

import ctypes
from unittest import TestCase
from unittest.mock import patch

from campusnet_guard.netpath import (
    choose_path,
    collect_host_path,
    decode_console_bytes,
    parse_ipconfig,
    parse_route_print,
)
from campusnet_guard.winnet import (
    IF_TYPE_ETHERNET,
    IF_TYPE_IEEE80211,
    IF_TYPE_PROP_VIRTUAL,
    IP_ADAPTER_ADDRESSES,
    MIB_IPFORWARD_ROW2,
    kind_for_nic,
)

PORTAL = "172.16.54.18"

IPCONFIG = """Windows IP 配置

以太网适配器 以太网:

   描述. . . . . . . . . . . . . . . : Realtek PCIe GbE Family Controller
   IPv4 地址 . . . . . . . . . . . . : 10.1.2.15(首选)
   子网掩码  . . . . . . . . . . . . : 255.255.255.0
   默认网关. . . . . . . . . . . . . : 10.1.2.1
   DHCP 已启用 . . . . . . . . . . . : 是

未知适配器 singbox_tun:

   描述. . . . . . . . . . . . . . . : sing-tun Tunnel
   IPv4 地址 . . . . . . . . . . . . : 172.18.0.1(首选)

以太网适配器 VirtualBox Host-Only Network:

   描述. . . . . . . . . . . . . . . : VirtualBox Host-Only Ethernet Adapter
   IPv4 地址 . . . . . . . . . . . . : 192.168.56.1(首选)

以太网适配器 VMware Network Adapter VMnet1:

   描述. . . . . . . . . . . . . . . : VMware Virtual Ethernet Adapter for VMnet1
   IPv4 地址 . . . . . . . . . . . . : 192.168.137.1(首选)

以太网适配器 VMware Network Adapter VMnet8:

   描述. . . . . . . . . . . . . . . : VMware Virtual Ethernet Adapter for VMnet8
   IPv4 地址 . . . . . . . . . . . . : 192.168.159.1(首选)
"""

ROUTE = """IPv4 路由表
===========================================================================
活动路由:
网络目标            网络掩码          网关       接口   跃点数
          0.0.0.0        128.0.0.0       172.18.0.2       172.18.0.1      0
        128.0.0.0        128.0.0.0       172.18.0.2       172.18.0.1      0
          0.0.0.0          0.0.0.0         10.1.2.1        10.1.2.15     25
         10.1.2.0    255.255.255.0         在链路上         10.1.2.15    281
       172.18.0.0    255.255.255.252         在链路上        172.18.0.1    256
===========================================================================
"""


def _gbk(text: str) -> bytes:
    return text.encode("gb18030")


class TestGbkConsole(TestCase):
    def test_cp936_restores_the_ethernet_name(self):
        raw = _gbk(IPCONFIG)
        self.assertNotIn("以太网", raw.decode("utf-8", errors="replace"))
        text = decode_console_bytes(raw, 936)
        self.assertIn("以太网", text)
        self.assertIn("Realtek", text)
        adapters = {adapter.name: adapter for adapter in parse_ipconfig(text)}
        self.assertEqual(adapters["以太网"].kind, "physical")
        self.assertEqual(adapters["以太网"].ipv4, ("10.1.2.15",))
        self.assertEqual(adapters["singbox_tun"].kind, "virtual")
        self.assertEqual(adapters["singbox_tun"].ipv4, ("172.18.0.1",))
        self.assertEqual(adapters["VirtualBox Host-Only Network"].kind, "virtual")
        self.assertEqual(adapters["VMware Network Adapter VMnet1"].kind, "virtual")
        self.assertEqual(adapters["VMware Network Adapter VMnet8"].kind, "virtual")

    def test_gbk_route_still_binds_the_physical_source(self):
        adapters = parse_ipconfig(decode_console_bytes(_gbk(IPCONFIG), 936))
        routes = parse_route_print(decode_console_bytes(_gbk(ROUTE), 936))
        on_link = [route for route in routes if route.destination == "10.1.2.0"]
        self.assertEqual(on_link[0].gateway, "")

        def connect(source, _dest, _port):
            return source == "10.1.2.15"

        choice = choose_path(
            adapters=adapters, routes=routes, portal_host=PORTAL, connect=connect,
        )
        text = "\n".join(choice.lines)
        self.assertTrue(choice.reachable)
        self.assertEqual(choice.source_ip, "10.1.2.15")
        self.assertEqual(choice.interface, "以太网")
        self.assertIn("singbox_tun", text)
        self.assertIn("172.18.0.2", text)
        self.assertNotIn("strict_route", text)
        self.assertNotEqual(choice.source_ip, "172.18.0.1")

    def test_failed_physical_connect_names_singbox_strict_route(self):
        adapters = parse_ipconfig(decode_console_bytes(_gbk(IPCONFIG), 936))
        routes = parse_route_print(decode_console_bytes(_gbk(ROUTE), 936))
        choice = choose_path(
            adapters=adapters,
            routes=routes,
            portal_host=PORTAL,
            connect=lambda _source, _dest, _port: False,
        )
        text = "\n".join(choice.lines)
        self.assertFalse(choice.reachable)
        self.assertIn("没有一块物理网卡能连上门户", text)
        self.assertIn("10.1.2.15", text)
        self.assertIn("strict_route", text)
        self.assertIn('route_exclude_address: ["172.16.0.0/12","10.0.0.0/8"]', text)
        self.assertIn('"outbound":"direct"', text)
        self.assertIn("tun.route-exclude-address", text)
        self.assertIn("IP-CIDR,172.16.54.18/32,DIRECT,no-resolve", text)
        self.assertIn("不会执行", text)

    def test_unknown_code_page_falls_back_to_gb18030(self):
        self.assertIn("以太网", decode_console_bytes("以太网".encode("gb18030"), None))


class TestNicKind(TestCase):
    def test_ethernet_with_address_and_gateway_is_physical(self):
        self.assertEqual(
            kind_for_nic(
                "以太网", "Realtek PCIe GbE Family Controller", IF_TYPE_ETHERNET,
                has_address=True, has_gateway=True, oper_up=True,
            ),
            "physical",
        )
        self.assertEqual(
            kind_for_nic(
                "WLAN", "Intel Wi-Fi 6", IF_TYPE_IEEE80211,
                has_address=True, has_gateway=True, oper_up=True,
            ),
            "physical",
        )

    def test_virtual_keywords_and_iftype_win(self):
        self.assertEqual(
            kind_for_nic(
                "以太网", "VMware Virtual Ethernet Adapter for VMnet8", IF_TYPE_ETHERNET,
                has_address=True, has_gateway=True, oper_up=True,
            ),
            "virtual",
        )
        self.assertEqual(
            kind_for_nic("singbox_tun", "sing-tun Tunnel", IF_TYPE_ETHERNET, has_address=True, has_gateway=True, oper_up=True),
            "virtual",
        )
        self.assertEqual(kind_for_nic("Meta", "Meta Tunnel", IF_TYPE_ETHERNET, has_address=True, has_gateway=True, oper_up=True), "virtual")
        self.assertEqual(kind_for_nic("本地连接", "Wintun", IF_TYPE_PROP_VIRTUAL, has_address=True, has_gateway=True, oper_up=True), "virtual")
        self.assertEqual(kind_for_nic("迅游", "xunyou tun", IF_TYPE_ETHERNET, has_address=True, has_gateway=True, oper_up=True), "virtual")
        self.assertEqual(kind_for_nic("以太网", "Realtek", IF_TYPE_ETHERNET, has_address=True, has_gateway=False, oper_up=True), "unknown")

    def test_injected_runner_does_not_call_win32(self):
        def runner(command):
            if command[:2] == ["ipconfig", "/all"]:
                return IPCONFIG
            if command[:2] == ["route", "print"]:
                return ROUTE
            return "直接访问（没有代理服务器）。"
        with patch("campusnet_guard.winnet.read_windows_snapshot", side_effect=AssertionError("api")):
            choice = collect_host_path(
                PORTAL,
                system_name="windows",
                runner=runner,
                connect=lambda source, _dest, _port: source == "10.1.2.15",
                resolved=[],
            )
        self.assertEqual(choice.source_ip, "10.1.2.15")


class TestWin32Layout(TestCase):
    def test_x64_offsets(self):
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            self.skipTest("只锁定 64 位 Windows ABI")
        self.assertEqual(ctypes.sizeof(MIB_IPFORWARD_ROW2), 104)
        self.assertEqual(MIB_IPFORWARD_ROW2.InterfaceIndex.offset, 8)
        self.assertEqual(MIB_IPFORWARD_ROW2.DestinationPrefix.offset, 12)
        self.assertEqual(MIB_IPFORWARD_ROW2.NextHop.offset, 44)
        self.assertEqual(MIB_IPFORWARD_ROW2.Metric.offset, 84)
        self.assertEqual(IP_ADAPTER_ADDRESSES.IfIndex.offset, 4)
        self.assertEqual(IP_ADAPTER_ADDRESSES.FriendlyName.offset, 72)
        self.assertEqual(IP_ADAPTER_ADDRESSES.IfType.offset, 100)
        self.assertEqual(IP_ADAPTER_ADDRESSES.FirstGatewayAddress.offset, 208)
