"""Cross-platform unit tests for portal route inspection and physical NIC socket binding.

All tests inject fake command runners, resolvers, interface-index lookups,
sockets, and setsockopt callables so they run deterministically on macOS,
Linux, and Windows without touching real network interfaces or routing tables.
"""

from __future__ import annotations

import gc
import io
import json
import socket
import struct
import weakref
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import MagicMock, patch

import requests

from cyber_lobster import cli, network_login
from cyber_lobster.config import GlobalConfig
from cyber_lobster.network_environment import (
    collect_network_environment_report,
)
from cyber_lobster.network_login import PortalCredentials
from cyber_lobster.portal_binding import (
    LINUX_SO_BINDTODEVICE,
    MACOS_IPV6_BOUND_IF,
    MACOS_IP_BOUND_IF,
    PortalDirectHTTPAdapter,
    PortalRouteInspection,
    WINDOWS_IPV6_UNICAST_IF,
    WINDOWS_IP_UNICAST_IF,
    WINDOWS_TARGET_IP_ENV,
    bind_socket_to_interface,
    build_socket_bind_option,
    diagnose_portal_binding,
    extract_portal_hostname,
    format_direct_rule_hint,
    format_portal_binding_lines,
    format_portal_url_host,
    inspect_portal_route,
    parse_portal_authority,
)

try:
    from cyber_lobster import gui
except ImportError:
    gui = None


class FakeSocket:
    """In-memory socket double supporting urllib3/http.client buffered reads."""

    def __init__(
        self,
        family: int = socket.AF_INET,
        socktype: int = socket.SOCK_STREAM,
        proto: int = 0,
        *,
        connect_error: OSError | None = None,
        http_response: bytes = b'HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\n{"result":"success"}',
    ) -> None:
        self.family = family
        self.socktype = socktype
        self.proto = proto
        self.connect_error = connect_error
        self.http_response = http_response
        self.sockopts: list[tuple[int, int, bytes | int]] = []
        self.connected_to: tuple[str, int] | None = None
        self.timeout: float | None = None
        self.bound_source: tuple[str, int] | None = None
        self.sent_payloads: list[bytes] = []
        self.closed = False

    def setsockopt(self, level: int, optname: int, value: bytes | int) -> None:
        self.sockopts.append((level, optname, value))

    def settimeout(self, timeout: float | None) -> None:
        self.timeout = timeout

    def bind(self, address: tuple[str, int]) -> None:
        self.bound_source = address

    def connect(self, address: tuple[str, int]) -> None:
        if self.connect_error is not None:
            raise self.connect_error
        self.connected_to = address

    def sendall(self, data: bytes) -> None:
        self.sent_payloads.append(bytes(data))

    def makefile(self, mode: str = "rb", buffering: int = -1):
        return io.BytesIO(self.http_response)

    def close(self) -> None:
        self.closed = True


class TestHostAndRuleFormatting(TestCase):
    def test_extracts_bare_ipv4_bare_ipv6_bracketed_ipv6_and_domains(self):
        self.assertEqual(extract_portal_hostname("172.16.54.18"), "172.16.54.18")
        self.assertEqual(extract_portal_hostname("172.16.54.18:801"), "172.16.54.18")
        self.assertEqual(extract_portal_hostname("2001:db8::18"), "2001:db8::18")
        self.assertEqual(extract_portal_hostname("[2001:db8::18]:8080"), "2001:db8::18")
        self.assertEqual(extract_portal_hostname("portal.campus.edu.cn:8080"), "portal.campus.edu.cn")

        self.assertEqual(format_portal_url_host("2001:db8::18"), "[2001:db8::18]")
        self.assertEqual(format_portal_url_host("[2001:db8::18]:8080"), "[2001:db8::18]:8080")
        self.assertEqual(format_portal_url_host("172.16.54.18:801"), "172.16.54.18:801")

        self.assertEqual(
            format_direct_rule_hint("172.16.54.18:801"),
            "IP-CIDR,172.16.54.18/32,DIRECT,no-resolve",
        )
        self.assertEqual(
            format_direct_rule_hint("2001:db8::18"),
            "IP-CIDR6,2001:db8::18/128,DIRECT,no-resolve",
        )
        self.assertEqual(
            format_direct_rule_hint("[2001:db8::18]:8080"),
            "IP-CIDR6,2001:db8::18/128,DIRECT,no-resolve",
        )
        self.assertEqual(
            format_direct_rule_hint("portal.campus.edu.cn"),
            "DOMAIN,portal.campus.edu.cn,DIRECT",
        )

    def test_rejects_scoped_ipv6_injection_and_malformed_authorities(self):
        malformed = (
            "",
            "fe80::1%en0",
            "fe80::1%eth0';Start-Process calc;'",
            "[fe80::1%eth0';calc;']:8080",
            "[2001:db8::18",
            "2001:db8::18]",
            "[172.16.54.18]:80",
            "172.16.54.18:0",
            "172.16.54.18:70000",
            "172.16.54.18:abc",
            "172.16.54.18:",
            "portal.example:",
            "[2001:db8::18]:",
            "user:pass@172.16.54.18",
            "172.16.54.18/eportal",
            "ftp://172.16.54.18",
        )
        for bad in malformed:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_portal_authority(bad)
                self.assertEqual(extract_portal_hostname(bad), "")

        called = False

        def forbid_runner(_cmd, **_kw):
            nonlocal called
            called = True
            return ""

        ins = inspect_portal_route(
            "[fe80::1%eth0';calc;']:8080",
            system_name="windows",
            runner=forbid_runner,
        )
        self.assertFalse(called)
        self.assertFalse(ins.bind_supported)
        self.assertIn("作用域", ins.fallback_reason)


class TestDarwinPortalBinding(TestCase):
    def test_darwin_utun_hijack_selects_physical_interface_and_sets_ip_bound_if(self):
        def runner(cmd):
            if cmd == ["route", "-n", "get", "172.16.54.18"]:
                return (
                    "   route to: 172.16.54.18\n"
                    "destination: 128.0.0.0\n"
                    "  interface: utun4\n"
                    "      flags: <UP,GATEWAY,DONE,STATIC>\n"
                )
            if cmd == ["netstat", "-rn", "-f", "inet"]:
                return (
                    "Routing tables\n\n"
                    "Internet:\n"
                    "Destination        Gateway            Flags               Netif Expire\n"
                    "0/1                198.18.0.1         UGScg               utun4\n"
                    "128.0/1            198.18.0.1         UGScg               utun4\n"
                    "default            10.20.0.1          UGScg               en0\n"
                    "default            10.30.0.1          UGScIg              en5\n"
                    "172.16/12          10.20.0.1          UGSc                en11\n"
                )
            raise AssertionError(f"unexpected command: {cmd}")

        indices = {"en0": 6, "en11": 14}
        inspection = inspect_portal_route(
            "172.16.54.18",
            system_name="darwin",
            runner=runner,
            nametoindex=indices.__getitem__,
        )

        self.assertTrue(inspection.route_is_tun)
        self.assertEqual(inspection.route_interface, "utun4")
        self.assertEqual(inspection.bind_interface, "en11")
        self.assertEqual(inspection.bind_interface_index, 14)
        self.assertTrue(inspection.bind_supported)

        recorded = []
        sock_v4 = FakeSocket(family=socket.AF_INET)
        bind_socket_to_interface(
            sock_v4,
            inspection,
            setsockopt_fn=lambda _s, lvl, opt, val: recorded.append((lvl, opt, val)),
        )
        self.assertEqual(recorded, [(socket.IPPROTO_IP, MACOS_IP_BOUND_IF, 14)])

    def test_darwin_ipv6_route_inspection_and_ipv6_bound_if(self):
        def runner(cmd):
            if cmd == ["route", "-n", "get", "-inet6", "2001:db8::18"]:
                return "  interface: utun7\n"
            if cmd == ["netstat", "-rn", "-f", "inet6"]:
                return (
                    "Internet6:\n"
                    "Destination                             Gateway                         Flags         Netif Expire\n"
                    "default                                 fe80::1%utun7                   UGc           utun7\n"
                    "default                                 fe80::1%en0                     UGcIg         en0\n"
                    "2001:db8::/32                           fe80::1%en6                     UGc           en6\n"
                )
            raise AssertionError(f"unexpected command: {cmd}")

        inspection = inspect_portal_route(
            "2001:db8::18",
            system_name="darwin",
            runner=runner,
            nametoindex={"en0": 4, "en6": 11}.__getitem__,
        )
        self.assertTrue(inspection.route_is_tun)
        self.assertEqual(inspection.bind_interface, "en6")
        self.assertEqual(inspection.bind_interface_index, 11)
        self.assertEqual(
            inspection.direct_rule_hint,
            "IP-CIDR6,2001:db8::18/128,DIRECT,no-resolve",
        )

        recorded_v6 = []
        bind_socket_to_interface(
            FakeSocket(family=socket.AF_INET6),
            inspection,
            setsockopt_fn=lambda _s, lvl, opt, val: recorded_v6.append((lvl, opt, val)),
        )
        self.assertEqual(recorded_v6, [(socket.IPPROTO_IPV6, MACOS_IPV6_BOUND_IF, 11)])

    def test_darwin_prefers_unscoped_default_over_scoped_backup(self):
        def runner(cmd):
            if cmd[:3] == ["route", "-n", "get"]:
                return "  interface: utun6\n"
            return (
                "Destination        Gateway            Flags               Netif Expire\n"
                "default            198.18.0.1         UGScg               utun6\n"
                "default            192.168.1.1        UGScIg              en0\n"
                "default            10.10.0.1          UGScg               en8\n"
            )

        inspection = inspect_portal_route(
            "172.16.54.18",
            system_name="darwin",
            runner=runner,
            nametoindex=lambda name: {"en0": 4, "en8": 9}[name],
        )
        self.assertEqual(inspection.bind_interface, "en8")
        self.assertEqual(inspection.bind_interface_index, 9)


class TestLinuxPortalBinding(TestCase):
    def test_linux_tun_route_selects_lowest_metric_physical_dev_and_null_terminated_opt(self):
        def runner(cmd):
            if cmd == ["ip", "-o", "route", "get", "172.16.54.18"]:
                return "172.16.54.18 dev tun0 table 2022 src 198.18.0.1 uid 1000\n"
            if cmd == ["ip", "-o", "route", "show"]:
                return (
                    "0.0.0.0/1 dev tun0 scope link\n"
                    "default via 10.0.0.1 dev wlan0 proto dhcp src 10.0.0.50 metric 600\n"
                    "default via 10.0.0.1 dev eno1 proto dhcp src 10.0.0.12 metric 100\n"
                    "172.17.0.0/16 dev docker0 proto kernel scope link src 172.17.0.1\n"
                )
            raise AssertionError(f"unexpected command: {cmd}")

        inspection = inspect_portal_route(
            "172.16.54.18:801",
            system_name="linux",
            runner=runner,
        )

        self.assertTrue(inspection.route_is_tun)
        self.assertEqual(inspection.route_interface, "tun0")
        self.assertEqual(inspection.bind_interface, "eno1")
        self.assertTrue(inspection.bind_supported)

        level, optname, optval = build_socket_bind_option(inspection, socket.AF_INET)
        self.assertEqual((level, optname, optval), (socket.SOL_SOCKET, LINUX_SO_BINDTODEVICE, b"eno1\x00"))
        self.assertEqual(LINUX_SO_BINDTODEVICE, 25)

    def test_linux_eperm_falls_back_in_diagnosis_and_recommends_direct_rule(self):
        def runner(cmd):
            if "get" in cmd:
                return "172.16.54.18 dev Mihomo src 198.18.0.1\n"
            return "default via 10.1.0.1 dev eth0 metric 100\n"

        def deny_bind(_sock, _lvl, _opt, _val):
            raise PermissionError(1, "Operation not permitted")

        diagnosis = diagnose_portal_binding(
            "172.16.54.18",
            system_name="linux",
            runner=runner,
            socket_factory=lambda family, socktype: FakeSocket(family, socktype),
            setsockopt_fn=deny_bind,
        )

        self.assertTrue(diagnosis.probe_attempted)
        self.assertFalse(diagnosis.bind_ready)
        self.assertIn("PermissionError", diagnosis.probe_error)
        self.assertTrue(diagnosis.needs_direct_rule_hint)

        rendered = "\n".join(format_portal_binding_lines(diagnosis))
        self.assertIn("Mihomo", rendered)
        self.assertIn("不可用/将回退", rendered)
        self.assertIn("IP-CIDR,172.16.54.18/32,DIRECT,no-resolve", rendered)


class TestWindowsPortalBinding(TestCase):
    def test_windows_wintun_passes_ip_via_env_and_uses_network_byte_order(self):
        ps_payload = {
            "Best": {
                "InterfaceIndex": 42,
                "InterfaceAlias": "Ethernet 3",
                "DestinationPrefix": "0.0.0.0/1",
                "NextHop": "198.18.0.1",
                "RouteMetric": 0,
                "InterfaceMetric": 1,
            },
            "Routes": [
                {
                    "InterfaceIndex": 42,
                    "InterfaceAlias": "Ethernet 3",
                    "DestinationPrefix": "0.0.0.0/1",
                    "NextHop": "198.18.0.1",
                    "RouteMetric": 0,
                    "InterfaceMetric": 1,
                },
                {
                    "InterfaceIndex": 19,
                    "InterfaceAlias": "vEthernet (WSL)",
                    "DestinationPrefix": "0.0.0.0/0",
                    "NextHop": "172.25.16.1",
                    "RouteMetric": 5,
                    "InterfaceMetric": 15,
                },
                {
                    "InterfaceIndex": 7,
                    "InterfaceAlias": "Ethernet",
                    "DestinationPrefix": "0.0.0.0/0",
                    "NextHop": "10.10.0.1",
                    "RouteMetric": 0,
                    "InterfaceMetric": 25,
                },
                {
                    "InterfaceIndex": 12,
                    "InterfaceAlias": "WLAN",
                    "DestinationPrefix": "0.0.0.0/0",
                    "NextHop": "10.20.0.1",
                    "RouteMetric": 0,
                    "InterfaceMetric": 35,
                },
            ],
            "Adapters": [
                {
                    "InterfaceIndex": 42,
                    "Name": "Ethernet 3",
                    "InterfaceDescription": "Wintun Userspace Tunnel",
                    "Status": "Up",
                    "Virtual": True,
                },
                {
                    "InterfaceIndex": 19,
                    "Name": "vEthernet (WSL)",
                    "InterfaceDescription": "Hyper-V Virtual Ethernet Adapter",
                    "Status": "Up",
                    "Virtual": True,
                },
                {
                    "InterfaceIndex": 7,
                    "Name": "Ethernet",
                    "InterfaceDescription": "Realtek PCIe GbE Family Controller",
                    "Status": "Disconnected",
                    "Virtual": False,
                },
                {
                    "InterfaceIndex": 12,
                    "Name": "WLAN",
                    "InterfaceDescription": "Intel(R) Wi-Fi 6 AX201 160MHz",
                    "Status": "Up",
                    "Virtual": False,
                },
            ],
            "PhysicalIndices": [7, 12],
        }

        seen_env = {}

        def runner(cmd, env=None):
            self.assertEqual(cmd[0], "powershell")
            self.assertNotIn("172.16.54.18", cmd[-1])
            seen_env.update(env or {})
            return json.dumps(ps_payload)

        inspection = inspect_portal_route(
            "172.16.54.18",
            system_name="windows",
            runner=runner,
        )

        self.assertEqual(seen_env, {WINDOWS_TARGET_IP_ENV: "172.16.54.18"})
        self.assertTrue(inspection.route_is_tun)
        self.assertEqual(inspection.route_interface, "Ethernet 3")
        self.assertEqual(inspection.route_interface_description, "Wintun Userspace Tunnel")
        self.assertEqual(inspection.bind_interface, "WLAN")
        self.assertEqual(inspection.bind_interface_index, 12)
        self.assertTrue(inspection.bind_supported)

        calls = []
        bind_socket_to_interface(
            FakeSocket(family=socket.AF_INET),
            inspection,
            setsockopt_fn=lambda _s, lvl, opt, val: calls.append((lvl, opt, val)),
        )
        self.assertEqual(
            calls,
            [(socket.IPPROTO_IP, WINDOWS_IP_UNICAST_IF, struct.pack("!I", 12))],
        )
        self.assertEqual(calls[0][2], b"\x00\x00\x00\x0c")

    def test_windows_ipv6_route_inspection_and_host_byte_order_unicast_if(self):
        ps_payload = {
            "Best": {
                "InterfaceIndex": 33,
                "InterfaceAlias": "SingBox",
                "DestinationPrefix": "::/1",
                "NextHop": "fe80::1",
                "RouteMetric": 0,
                "InterfaceMetric": 1,
            },
            "Routes": [
                {
                    "InterfaceIndex": 15,
                    "InterfaceAlias": "Ethernet",
                    "DestinationPrefix": "2001:db8::/32",
                    "NextHop": "fe80::2",
                    "RouteMetric": 0,
                    "InterfaceMetric": 25,
                },
            ],
            "Adapters": [
                {
                    "InterfaceIndex": 33,
                    "Name": "SingBox",
                    "InterfaceDescription": "SingBox Tunnel",
                    "Status": "Up",
                    "Virtual": True,
                },
                {
                    "InterfaceIndex": 15,
                    "Name": "Ethernet",
                    "InterfaceDescription": "Intel(R) Ethernet Controller",
                    "Status": "Up",
                    "Virtual": False,
                },
            ],
            "PhysicalIndices": [15],
        }
        seen_env = {}

        def runner(_cmd, env=None):
            seen_env.update(env or {})
            return json.dumps(ps_payload)

        inspection = inspect_portal_route(
            "[2001:db8::18]:8080",
            system_name="windows",
            runner=runner,
        )
        self.assertEqual(seen_env, {WINDOWS_TARGET_IP_ENV: "2001:db8::18"})
        self.assertTrue(inspection.route_is_tun)
        self.assertEqual(inspection.bind_interface, "Ethernet")
        self.assertEqual(inspection.bind_interface_index, 15)

        calls_v6 = []
        bind_socket_to_interface(
            FakeSocket(family=socket.AF_INET6),
            inspection,
            setsockopt_fn=lambda _s, lvl, opt, val: calls_v6.append((lvl, opt, val)),
        )
        self.assertEqual(
            calls_v6,
            [(socket.IPPROTO_IPV6, WINDOWS_IPV6_UNICAST_IF, struct.pack("=I", 15))],
        )

    def test_windows_rejects_plain_alias_virtual_missing_metadata_and_down_best_adapter(self):
        # Best is index 50 ("Ethernet 4", Virtual=True with benign description).
        # Routes also contains index 99 (missing from Adapters) and index 8 (Disconnected),
        # plus index 11 (physical, Up, in PhysicalIndices).
        ps_payload = {
            "Best": {
                "InterfaceIndex": 50,
                "InterfaceAlias": "Ethernet 4",
                "DestinationPrefix": "0.0.0.0/0",
                "NextHop": "10.99.0.1",
                "RouteMetric": 0,
                "InterfaceMetric": 5,
            },
            "Routes": [
                {
                    "InterfaceIndex": 50,
                    "InterfaceAlias": "Ethernet 4",
                    "DestinationPrefix": "0.0.0.0/0",
                    "NextHop": "10.99.0.1",
                    "RouteMetric": 0,
                    "InterfaceMetric": 5,
                },
                {
                    "InterfaceIndex": 99,
                    "InterfaceAlias": "Ethernet 9",
                    "DestinationPrefix": "172.16.0.0/12",
                    "NextHop": "172.16.0.1",
                    "RouteMetric": 0,
                    "InterfaceMetric": 1,
                },
                {
                    "InterfaceIndex": 8,
                    "InterfaceAlias": "Ethernet",
                    "DestinationPrefix": "172.16.0.0/12",
                    "NextHop": "172.16.0.1",
                    "RouteMetric": 0,
                    "InterfaceMetric": 10,
                },
                {
                    "InterfaceIndex": 11,
                    "InterfaceAlias": "Wi-Fi",
                    "DestinationPrefix": "0.0.0.0/0",
                    "NextHop": "10.20.0.1",
                    "RouteMetric": 0,
                    "InterfaceMetric": 30,
                },
            ],
            "Adapters": [
                {
                    "InterfaceIndex": 50,
                    "Name": "Ethernet 4",
                    "InterfaceDescription": "Contoso Virtual NIC",
                    "Status": "Up",
                    "Virtual": True,
                },
                {
                    "InterfaceIndex": 8,
                    "Name": "Ethernet",
                    "InterfaceDescription": "Realtek PCIe GbE",
                    "Status": "Disconnected",
                    "Virtual": False,
                },
                {
                    "InterfaceIndex": 11,
                    "Name": "Wi-Fi",
                    "InterfaceDescription": "Intel(R) Wi-Fi 6E",
                    "Status": "Up",
                    "Virtual": False,
                },
            ],
            "PhysicalIndices": [8, 11],
        }

        inspection = inspect_portal_route(
            "172.16.54.18",
            system_name="windows",
            runner=lambda _cmd, **_kw: json.dumps(ps_payload),
        )
        self.assertEqual(inspection.bind_interface, "Wi-Fi")
        self.assertEqual(inspection.bind_interface_index, 11)
        self.assertTrue(inspection.bind_supported)

        # If no physical Up adapter exists at all, bind_supported must be False.
        ps_no_phys = dict(ps_payload, PhysicalIndices=[8])
        no_bind = inspect_portal_route(
            "172.16.54.18",
            system_name="windows",
            runner=lambda _cmd, **_kw: json.dumps(ps_no_phys),
        )
        self.assertFalse(no_bind.bind_supported)

        # Missing Virtual field even when PhysicalIndices includes index 11 must fail closed.
        ps_missing_virtual = {
            "Best": {"InterfaceIndex": 11, "InterfaceAlias": "Wi-Fi", "DestinationPrefix": "0.0.0.0/0"},
            "Routes": [{"InterfaceIndex": 11, "InterfaceAlias": "Wi-Fi", "DestinationPrefix": "0.0.0.0/0"}],
            "Adapters": [{"InterfaceIndex": 11, "Name": "Wi-Fi", "InterfaceDescription": "Intel Wi-Fi", "Status": "Up"}],
            "PhysicalIndices": [11],
        }
        self.assertFalse(
            inspect_portal_route(
                "172.16.54.18",
                system_name="windows",
                runner=lambda _cmd, **_kw: json.dumps(ps_missing_virtual),
            ).bind_supported
        )

        # Missing PhysicalIndices even when Virtual=False must also fail closed.
        ps_missing_physical_list = {
            "Best": {"InterfaceIndex": 11, "InterfaceAlias": "Wi-Fi", "DestinationPrefix": "0.0.0.0/0"},
            "Routes": [{"InterfaceIndex": 11, "InterfaceAlias": "Wi-Fi", "DestinationPrefix": "0.0.0.0/0"}],
            "Adapters": [
                {
                    "InterfaceIndex": 11,
                    "Name": "Wi-Fi",
                    "InterfaceDescription": "Intel Wi-Fi",
                    "Status": "Up",
                    "Virtual": False,
                }
            ],
        }
        self.assertFalse(
            inspect_portal_route(
                "172.16.54.18",
                system_name="windows",
                runner=lambda _cmd, **_kw: json.dumps(ps_missing_physical_list),
            ).bind_supported
        )


class TestDualStackFakeIpAndAdapterFallback(TestCase):
    def test_fake_ip_in_multi_record_resolution_is_detected(self):
        inspection = inspect_portal_route(
            "portal.campus.edu.cn:8080",
            system_name="darwin",
            resolver=lambda _host: ["172.16.54.18", "198.18.0.42"],
            runner=lambda cmd: "  interface: utun4\n" if cmd[0] == "route" else (
                "Destination Gateway Flags Netif Expire\n"
                "default 10.0.0.1 UGScg en0\n"
            ),
            nametoindex=lambda _name: 6,
        )

        self.assertTrue(inspection.fake_ip_detected)
        self.assertFalse(inspection.bind_supported)
        self.assertIn("Fake-IP", inspection.fallback_reason)
        self.assertEqual(inspection.direct_rule_hint, "DOMAIN,portal.campus.edu.cn,DIRECT")

    def test_dual_stack_candidate_failure_still_binds_second_candidate_with_matching_family(self):
        inspected_ips: list[str] = []

        def inspect_candidate(host: str, candidate_ip: str) -> PortalRouteInspection:
            inspected_ips.append(candidate_ip)
            if ":" in candidate_ip:
                return PortalRouteInspection(
                    host=host,
                    hostname="portal.campus.edu.cn",
                    target_ip=candidate_ip,
                    system_name="darwin",
                    route_interface="utun4",
                    route_is_tun=True,
                    bind_interface="en6",
                    bind_interface_index=11,
                    bind_supported=True,
                    direct_rule_hint="DOMAIN,portal.campus.edu.cn,DIRECT",
                )
            return PortalRouteInspection(
                host=host,
                hostname="portal.campus.edu.cn",
                target_ip=candidate_ip,
                system_name="darwin",
                route_interface="utun4",
                route_is_tun=True,
                bind_interface="en0",
                bind_interface_index=6,
                bind_supported=True,
                direct_rule_hint="DOMAIN,portal.campus.edu.cn,DIRECT",
            )

        bind_calls: list[tuple[int, int, int, bytes | int]] = []

        def make_socket(af, socktype, proto=0):
            # IPv6 fails both bound and unbound connect; IPv4 succeeds on bound connect.
            err = OSError(65, "No route to IPv6 host") if af == socket.AF_INET6 else None
            return FakeSocket(af, socktype, proto, connect_error=err)

        adapter = PortalDirectHTTPAdapter(
            host="portal.campus.edu.cn",
            route_inspector=inspect_candidate,
            socket_factory=make_socket,
            getaddrinfo_fn=lambda _host, port, *_rest: [
                (socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("2001:db8::18", port, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.16.54.18", port)),
            ],
            setsockopt_fn=lambda sock, lvl, opt, val: bind_calls.append((sock.family, lvl, opt, val)),
        )
        with requests.Session() as session:
            session.trust_env = False
            session.mount("http://", adapter)
            resp = session.post("http://portal.campus.edu.cn/eportal/InterFace.do?method=login", data={"a": "1"})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(inspected_ips, ["2001:db8::18", "172.16.54.18"])
        self.assertEqual(
            bind_calls,
            [
                (socket.AF_INET6, socket.IPPROTO_IPV6, MACOS_IPV6_BOUND_IF, 11),
                (socket.AF_INET, socket.IPPROTO_IP, MACOS_IP_BOUND_IF, 6),
            ],
        )
        self.assertTrue(adapter.state.bound_succeeded)

    def test_adapter_falls_back_to_unbound_socket_when_setsockopt_fails_even_without_tun(self):
        inspection = PortalRouteInspection(
            host="172.16.54.18",
            hostname="172.16.54.18",
            target_ip="172.16.54.18",
            system_name="linux",
            route_interface="eth0",
            route_is_tun=False,
            bind_interface="eth0",
            bind_supported=True,
            direct_rule_hint="IP-CIDR,172.16.54.18/32,DIRECT,no-resolve",
        )
        created_sockets: list[FakeSocket] = []

        def make_socket(af, socktype, proto=0):
            sock = FakeSocket(af, socktype, proto)
            created_sockets.append(sock)
            return sock

        adapter = PortalDirectHTTPAdapter(
            host="172.16.54.18",
            inspection=inspection,
            socket_factory=make_socket,
            getaddrinfo_fn=lambda host, port, *_rest: [
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", (host, port))
            ],
            setsockopt_fn=lambda *_args: (_ for _ in ()).throw(PermissionError(1, "Operation not permitted")),
        )
        with requests.Session() as session:
            session.trust_env = False
            session.mount("http://", adapter)
            resp = session.post("http://172.16.54.18/eportal/InterFace.do?method=login", data={"a": "1"})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(created_sockets), 1)
        self.assertEqual(created_sockets[0].connected_to, ("172.16.54.18", 80))
        self.assertTrue(adapter.state.fell_back)
        self.assertEqual(
            adapter.fallback_direct_rule_hint(),
            "IP-CIDR,172.16.54.18/32,DIRECT,no-resolve",
        )
        self.assertIn("Operation not permitted", adapter.fallback_summary())

    def test_adapter_falls_back_to_unbound_connect_when_bound_connect_fails(self):
        inspection = PortalRouteInspection(
            host="172.16.54.18",
            hostname="172.16.54.18",
            target_ip="172.16.54.18",
            system_name="windows",
            route_interface="Mihomo",
            route_is_tun=True,
            bind_interface="WLAN",
            bind_interface_index=12,
            bind_supported=True,
            direct_rule_hint="IP-CIDR,172.16.54.18/32,DIRECT,no-resolve",
        )
        sockets_created: list[FakeSocket] = []

        def make_socket(af, socktype, proto=0):
            err = OSError(10051, "Network is unreachable") if not sockets_created else None
            sock = FakeSocket(af, socktype, proto, connect_error=err)
            sockets_created.append(sock)
            return sock

        bind_calls = []
        adapter = PortalDirectHTTPAdapter(
            host="172.16.54.18",
            inspection=inspection,
            socket_factory=make_socket,
            getaddrinfo_fn=lambda host, port, *_rest: [
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", (host, port))
            ],
            setsockopt_fn=lambda _s, lvl, opt, val: bind_calls.append((lvl, opt, val)),
        )
        with requests.Session() as session:
            session.trust_env = False
            session.mount("http://", adapter)
            resp = session.post("http://172.16.54.18/eportal/InterFace.do?method=login", data={"a": "1"})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(sockets_created), 2)
        self.assertTrue(sockets_created[0].closed)
        self.assertEqual(len(bind_calls), 1)
        self.assertTrue(adapter.state.fell_back)

    def test_missing_querystring_runs_real_detect_probe_and_catches_external_fake_ip(self):
        bind_calls = []

        def make_probe_socket(af, socktype, proto=0):
            return FakeSocket(
                af,
                socktype,
                proto,
                http_response=b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK",
            )

        orig_detect = network_login.detect_query_string

        def detect_with_injected_transport(*args, **kwargs):
            kwargs["adapter_kwargs"] = {
                "socket_factory": make_probe_socket,
                "getaddrinfo_fn": lambda _host, port, *_rest: [
                    (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("198.18.0.99", port))
                ],
                "setsockopt_fn": lambda *_a: bind_calls.append(_a),
            }
            return orig_detect(*args, **kwargs)

        creds = PortalCredentials(user_id="u1", password="a" * 256, query_string="")
        with patch.object(network_login, "detect_query_string", side_effect=detect_with_injected_transport):
            result = network_login.login(creds, host="172.16.54.18")

        self.assertEqual(bind_calls, [])
        self.assertFalse(result.success)
        self.assertIn("Fake-IP", result.error)
        self.assertIn("DOMAIN,www.baidu.com,DIRECT", result.error)
        self.assertIn("IP-CIDR,172.16.54.18/32,DIRECT,no-resolve", result.error)

    def test_ipv6_portal_cookies_are_sent_and_isolated_to_portal_origin(self):
        for host in ("2001:db8::18", "[2001:db8::18]:8080"):
            with self.subTest(host=host), network_login.create_session(retries=0, host=host) as session:
                network_login.inject_cookies(session, host, username="u1")
                url_host = format_portal_url_host(host)
                portal_req = session.prepare_request(
                    requests.Request("POST", f"http://{url_host}/eportal/InterFace.do?method=login")
                )
                cookie_hdr = portal_req.headers.get("Cookie", "")
                self.assertIn("EPORTAL_COOKIE_DOMAIN=true", cookie_hdr)
                self.assertIn("EPORTAL_COOKIE_USERNAME=u1", cookie_hdr)

                external_req = session.prepare_request(requests.Request("GET", "http://www.baidu.com/"))
                self.assertIsNone(external_req.headers.get("Cookie"))

    def test_sessions_are_deterministically_closed_and_adapter_has_no_ref_cycle(self):
        # 1. Verify no reference cycle keeps PortalDirectHTTPAdapter alive without cyclic GC.
        was_enabled = gc.isenabled()
        gc.disable()
        try:
            session = network_login.create_session(retries=1, host="172.16.54.18")
            adapter = session.get_adapter("http://172.16.54.18")
            ref = weakref.ref(adapter)
            del adapter
            session.close()
            del session
            self.assertIsNone(ref())
        finally:
            if was_enabled:
                gc.enable()

        # 2. Internal sessions are closed on both success and failure; caller session stays open.
        internal = MagicMock()
        internal.post.return_value = SimpleNamespace(status_code=200, content=b'{"result":"success"}')
        creds = PortalCredentials(user_id="u1", password="a" * 256, query_string="wlanuserip=198.51.100.2")

        with patch.object(network_login, "create_session", return_value=internal), \
             patch.object(network_login, "detect_query_string", return_value=""):
            ok_res = network_login.login(creds, host="172.16.54.18")
        self.assertTrue(ok_res.success)
        internal.close.assert_called_once()

        caller_session = MagicMock()
        caller_session.post.return_value = SimpleNamespace(status_code=200, content=b'{"result":"success"}')
        with patch.object(network_login, "detect_query_string", return_value=""):
            network_login.login(creds, host="172.16.54.18", session=caller_session)
        caller_session.close.assert_not_called()

        logout_session = MagicMock()
        logout_session.post.side_effect = requests.exceptions.ConnectionError("offline")
        with patch.object(network_login, "create_session", return_value=logout_session):
            out_res = network_login.logout("172.16.54.18")
        self.assertFalse(out_res.success)
        logout_session.close.assert_called_once()

        # 3. Even if inject_cookies raises inside login(), internal session is still closed.
        boom_session = MagicMock()
        with patch.object(network_login, "create_session", return_value=boom_session), \
             patch.object(network_login, "inject_cookies", side_effect=RuntimeError("cookie boom")):
            with self.assertRaises(RuntimeError):
                network_login.login(creds, host="172.16.54.18")
        boom_session.close.assert_called_once()


class TestDoctorAndGuiDirectRulePrompts(TestCase):
    def test_doctor_distinguishes_option_probe_from_fallback_and_prints_direct_rule(self):
        cfg = GlobalConfig(
            current_user_id="u1",
            accounts={"u1": {"password": "pw", "service": "DX", "host": "172.16.54.18"}},
        )
        fallback_report = collect_network_environment_report(
            environ={},
            system_name="linux",
            portal_host="172.16.54.18",
            runner=lambda cmd: (
                "172.16.54.18 dev tun0 src 198.18.0.1\n"
                if "route" in cmd and "get" in cmd
                else "default via 10.0.0.1 dev eth0 metric 100\n"
                if "route" in cmd
                else "3: tun0: <POINTOPOINT,UP> mtu 1500\n"
            ),
            socket_factory=lambda family, socktype: FakeSocket(family, socktype),
            setsockopt_fn=lambda *_args: (_ for _ in ()).throw(PermissionError("Operation not permitted")),
        )

        buf = io.StringIO()
        with patch.object(cli, "load_config", return_value=cfg), \
             patch.object(cli, "check_connectivity", return_value=False), \
             patch.object(cli, "collect_network_environment_report", return_value=fallback_report), \
             redirect_stdout(buf):
            code = cli.cmd_doctor(SimpleNamespace())

        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("tun0", output)
        self.assertIn("不可用/将回退", output)
        self.assertIn("IP-CIDR,172.16.54.18/32,DIRECT,no-resolve", output)

        ok_probe_diag = diagnose_portal_binding(
            "172.16.54.18",
            system_name="darwin",
            runner=lambda cmd: "  interface: utun4\n" if cmd[0] == "route" else (
                "Destination Gateway Flags Netif Expire\n"
                "default 10.0.0.1 UGScg en0\n"
            ),
            nametoindex=lambda _n: 6,
            socket_factory=lambda family, socktype: FakeSocket(family, socktype),
            setsockopt_fn=lambda *_args: None,
        )
        ok_lines = "\n".join(format_portal_binding_lines(ok_probe_diag))
        self.assertIn("选项测试通过", ok_lines)
        self.assertIn("自动回退默认路由", ok_lines)

    @skipIf(gui is None, "tkinter 不可用")
    def test_gui_network_event_defers_direct_rule_until_failed_login(self):
        import queue

        report = collect_network_environment_report(
            environ={},
            system_name="darwin",
            portal_host="172.16.54.18",
            runner=lambda cmd: "  interface: utun4\n" if cmd[0] == "route" else "",
            nametoindex=lambda _name: 6,
        )
        logged: list[str] = []
        q: queue.Queue = queue.Queue()
        q.put(("network", (False, report)))

        dummy_gui = SimpleNamespace(
            events=q,
            status_var=MagicMock(),
            _log=logged.append,
            after=lambda *_args: None,
            _drain_events=lambda: None,
        )
        gui.CyberLobsterGUI._drain_events(dummy_gui)

        full_log = "\n".join(logged)
        self.assertIn("utun4", full_log)
        self.assertIn("无法指定物理网卡", full_log)
        self.assertNotIn("DIRECT", full_log)
        failure = network_login.LoginResult(success=False, error="连接失败")
        with network_login.create_session(host="172.16.54.18") as session:
            adapter = session.get_adapter("http://172.16.54.18")
            adapter.state.record_fallback("绑定不可用", report.portal_binding.inspection.direct_rule_hint)
            network_login._attach_binding_fallback_hint(session, "172.16.54.18", failure)
        q.put(("login", ("测试登录", failure)))
        gui.CyberLobsterGUI._drain_events(dummy_gui)
        self.assertIn("IP-CIDR,172.16.54.18/32,DIRECT,no-resolve", logged[-1])


class TestLivePortalTrace(TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from cyber_lobster import portal_trace

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "app-events.jsonl"
        self.enter_trace = patch.object(portal_trace, "_path", None)
        self.enter_trace.start()
        self.addCleanup(self.enter_trace.stop)
        portal_trace.enable(self.path.parent)
        self.inspection = PortalRouteInspection(
            host="portal.invalid", system_name="darwin", route_interface="utun7",
            route_is_tun=True, bind_supported=True, bind_interface="en0", bind_interface_index=6,
        )

    def session(self, *sockets):
        factory = MagicMock(side_effect=sockets)
        adapter = PortalDirectHTTPAdapter(
            host="portal.invalid", inspection=self.inspection, socket_factory=factory,
            getaddrinfo_fn=lambda host, port, *_: [
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("192.0.2.1", port))],
        )
        session = requests.Session()
        session.trust_env = False
        session.mount("http://", adapter)
        self.addCleanup(session.close)
        return session

    def events(self):
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def test_key_and_login_reuse_socket_with_no_secrets(self):
        sock = FakeSocket()
        sock.getsockname = lambda: ("192.0.2.4", 54444)
        sock.getsockopt = MagicMock(return_value=6)
        session = self.session(sock)
        creds = PortalCredentials("private-student", "a" * 256, query_string="private-query")
        with patch("sys.platform", "darwin"), patch("socket.if_indextoname", return_value="en0"), \
             patch("urllib3.connectionpool.is_connection_dropped", return_value=False), \
             patch.object(network_login, "detect_query_string", return_value=""):
            session.post("http://portal.invalid/eportal/InterFace.do?method=pageInfo",
                         data={"queryString": "private-query"}, headers={"Cookie": "private-cookie"})
            result = network_login.login(creds, host="portal.invalid", session=session)
        self.assertTrue(result.success)
        rows = self.events()
        self.assertEqual([e.get("op") for e in rows], [None, "key", "login", None])
        self.assertEqual(rows[2]["mode"], "bound")
        self.assertEqual(rows[2]["bound"], "en0")
        self.assertEqual(rows[2]["source"], "192.0.2.4")
        self.assertEqual(rows[3]["outcome"], "success")
        sock.getsockopt.assert_called_with(socket.IPPROTO_IP, MACOS_IP_BOUND_IF)
        for marker in ("private-", "a" * 64, "InterFace.do", "result\":"):
            self.assertNotIn(marker, self.path.read_text())

    def test_connect_fallback_reports_actual_socket(self):
        failed = FakeSocket(connect_error=OSError("unreachable"))
        fallback = FakeSocket()
        fallback.getsockname = lambda: ("192.0.2.99", 55000)
        fallback.getsockopt = lambda *args: bytes(4) if len(args) == 3 else 0
        session = self.session(failed, fallback)
        session.post("http://portal.invalid/eportal/InterFace.do?method=login")
        row = self.events()[-1]
        self.assertEqual((row["mode"], row["source"], row["bound"]),
                         ("connect_failed", "192.0.2.99", "-"))
        self.assertFalse(failed.sent_payloads)

    def test_trace_write_failure_never_retries_post(self):
        from cyber_lobster import portal_trace
        sock = FakeSocket()
        session = self.session(sock)
        with patch.object(portal_trace, "_write", side_effect=OSError("disk full")), \
             patch.object(network_login, "detect_query_string", return_value=""):
            result = network_login.login(PortalCredentials("u", "a" * 256, query_string="qs"),
                                         host="portal.invalid", session=session)
        self.assertTrue(result.success)
        self.assertEqual(b"".join(sock.sent_payloads).count(b"POST "), 1)

    def test_no_query_is_not_a_login_post(self):
        with patch.object(network_login, "detect_query_string", return_value=""):
            result = network_login.login(PortalCredentials("u", "pw"), host="portal.invalid")
        self.assertFalse(result.submitted)
        self.assertEqual(self.events()[-1]["outcome"], "no_query")
        self.assertFalse(any(e["kind"] == "app_request" for e in self.events()))

    def test_windows_index_readback(self):
        from cyber_lobster import portal_trace
        with patch("sys.platform", "win32"):
            for family, order in [(socket.AF_INET, "!I"), (socket.AF_INET6, "=I")]:
                sock = FakeSocket(family)
                sock.getsockopt = MagicMock(return_value=struct.pack(order, 19))
                self.assertEqual(portal_trace._bound_iface(sock), "#19")
