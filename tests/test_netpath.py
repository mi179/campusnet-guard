"""路由、fake-ip 和虚拟网卡选择。夹具来自 route print / ipconfig / ip route / netstat -rn 的记录格式。"""

import ast
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.request import ProxyHandler

from campusnet_guard.eportal import backoff
from campusnet_guard.netpath import (
    choose_path,
    classify_adapter,
    parse_gsettings_proxy,
    parse_ifconfig,
    parse_ip_addr,
    parse_ip_route,
    parse_ipconfig,
    parse_netstat_rn,
    parse_route_print,
    parse_scutil_proxy,
    parse_winhttp,
)
from campusnet_guard.network import build_probe_opener

FIXTURES = Path(__file__).parent / "fixtures" / "netpath"
PORTAL = "172.16.54.18"


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestAdapterKinds(TestCase):
    def test_mihomo_meta_and_vmware_are_virtual_wifi_is_physical(self):
        self.assertEqual(classify_adapter("Meta"), "virtual")
        self.assertEqual(classify_adapter("Meta1"), "virtual")
        self.assertEqual(classify_adapter("WLAN"), "physical")
        self.assertEqual(classify_adapter("Ethernet", "Intel Wi-Fi 6"), "physical")
        self.assertEqual(
            classify_adapter("Ethernet", "VMware Virtual Ethernet Adapter for VMnet8"),
            "virtual",
        )


class TestWindowsFixtures(TestCase):
    def test_tun_on_still_prefers_wlan_and_names_meta(self):
        adapters = parse_ipconfig(_text("windows-tun-on-ipconfig.txt"))
        routes = parse_route_print(_text("windows-tun-on-route.txt"))
        names = {adapter.name: adapter.kind for adapter in adapters}
        self.assertEqual(names["Meta"], "virtual")
        self.assertEqual(names["VMware Network Adapter VMnet8"], "virtual")
        self.assertEqual(names["WLAN"], "physical")

        def connect(source, _dest, _port):
            return source == "10.20.30.40"

        choice = choose_path(
            adapters=adapters, routes=routes, portal_host=PORTAL, connect=connect,
        )
        text = "\n".join(choice.lines)
        self.assertTrue(choice.reachable)
        self.assertEqual(choice.source_ip, "10.20.30.40")
        self.assertEqual(choice.interface, "WLAN")
        self.assertIn("Meta", text)
        self.assertIn("198.18.0.2", text)
        self.assertIn("VMware", text)
        self.assertIn("fake-ip", text)
        self.assertNotEqual(choice.source_ip, "198.18.0.1")
        self.assertIn("不会执行", choice.remedies)

    def test_vmnet_address_is_never_the_login_source(self):
        adapters = parse_ipconfig(_text("windows-tun-on-ipconfig.txt"))
        routes = parse_route_print(_text("windows-tun-on-route.txt"))

        def connect(source, _dest, _port):
            return source == "192.168.188.1"

        choice = choose_path(
            adapters=adapters, routes=routes, portal_host=PORTAL, connect=connect,
        )
        self.assertFalse(choice.reachable)
        self.assertEqual(choice.source_ip, "")
        text = "\n".join(choice.lines)
        self.assertIn("VMware", text)
        self.assertIn("Meta", text)
        self.assertIn("10.20.30.40", text)
        self.assertNotIn("strict_route", text)

    def test_chinese_ipconfig_recognizes_the_same_adapters(self):
        adapters = {adapter.name: adapter for adapter in parse_ipconfig(_text("windows-zh-ipconfig.txt"))}
        self.assertEqual(adapters["WLAN"].kind, "physical")
        self.assertEqual(adapters["WLAN"].ipv4, ("10.20.30.40",))
        self.assertEqual(adapters["Meta"].kind, "virtual")
        self.assertIn("198.18.0.2", adapters["Meta"].dns)
        self.assertEqual(adapters["VMware Network Adapter VMnet8"].kind, "virtual")


class TestLinuxAndDarwinFixtures(TestCase):
    def test_linux_tun_on_binds_the_physical_address(self):
        adapters = parse_ip_addr(_text("linux-tun-on-addr.txt"))
        routes = parse_ip_route(_text("linux-tun-on-route.txt"))

        def connect(source, _dest, _port):
            return source == "10.20.30.40"

        choice = choose_path(
            adapters=adapters, routes=routes, portal_host=PORTAL, connect=connect,
        )
        self.assertTrue(choice.reachable)
        self.assertEqual(choice.source_ip, "10.20.30.40")
        self.assertIn("tun0", "\n".join(choice.lines))

    def test_idle_tun_is_not_described_as_the_cause(self):
        adapters = parse_ip_addr(_text("linux-tun-on-addr.txt"))
        routes = parse_ip_route(_text("linux-idle-tun-route.txt"))
        choice = choose_path(
            adapters=adapters,
            routes=routes,
            portal_host=PORTAL,
            connect=lambda source, _dest, _port: source == "10.20.30.40",
        )
        text = "\n".join(choice.lines)
        self.assertTrue(choice.reachable)
        self.assertIn("不在通往门户的路由上", text)
        self.assertIn("tun0", text)

    def test_darwin_netstat_prefers_en0_over_utun(self):
        adapters = parse_ifconfig(_text("darwin-tun-on-ifconfig.txt"))
        routes = parse_netstat_rn(_text("darwin-tun-on-netstat.txt"))
        choice = choose_path(
            adapters=adapters,
            routes=routes,
            portal_host=PORTAL,
            connect=lambda source, _dest, _port: source == "10.20.30.40",
        )
        self.assertTrue(choice.reachable)
        self.assertEqual(choice.interface, "en0")
        self.assertIn("utun4", "\n".join(choice.lines))


class TestFakeIpAndProxy(TestCase):
    def test_hostname_resolved_to_fake_ip_is_not_used_as_the_portal(self):
        choice = choose_path(
            adapters=[],
            routes=[],
            portal_host="portal.example.edu",
            resolved=["198.18.0.5"],
            connect=lambda *_args: True,
        )
        self.assertTrue(choice.fake_ip)
        self.assertFalse(choice.reachable)
        self.assertEqual(choice.portal_ip, "")
        self.assertIn("198.18.0.5", "\n".join(choice.lines))
        self.assertIn("fake-ip-filter", choice.remedies)

    def test_numeric_portal_is_not_replaced_by_a_fake_dns_answer(self):
        choice = choose_path(
            adapters=parse_ip_addr(_text("linux-tun-on-addr.txt")),
            routes=parse_ip_route(_text("linux-idle-tun-route.txt")),
            portal_host=PORTAL,
            resolved=["198.18.0.5"],
            connect=lambda source, _dest, _port: source == "10.20.30.40",
        )
        self.assertEqual(choice.portal_ip, PORTAL)
        self.assertNotIn("门户域名", "\n".join(choice.lines))

    def test_proxy_parsers(self):
        enabled, detail = parse_winhttp(_text("winhttp-proxy.txt"))
        self.assertTrue(enabled)
        self.assertIn("127.0.0.1:7890", detail)
        self.assertEqual(parse_winhttp("Direct access (no proxy server).")[0], False)
        self.assertEqual(parse_scutil_proxy(_text("scutil-proxy.txt"))[0], True)
        self.assertEqual(parse_gsettings_proxy("'manual'")[0], True)
        self.assertEqual(parse_gsettings_proxy("'none'")[0], False)

    def test_probe_opener_does_not_keep_environment_proxies(self):
        # An empty ProxyHandler is dropped by urllib because it installs no
        # protocol methods. Passing it still suppresses the default handler,
        # which would otherwise read HTTP_PROXY at construction time.
        env = {
            "http_proxy": "http://127.0.0.1:9",
            "https_proxy": "http://127.0.0.1:9",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "http://127.0.0.1:9",
        }
        with patch.dict("os.environ", env):
            opener = build_probe_opener("10.20.30.40")
            bare = build_probe_opener(None)
        for candidate in (opener, bare):
            self.assertFalse(
                any(
                    isinstance(handler, ProxyHandler) and handler.proxies
                    for handler in candidate.handlers
                )
            )
            for protocol in ("http", "https"):
                self.assertFalse(
                    any(isinstance(handler, ProxyHandler) for handler in candidate.handle_open[protocol])
                )
        self.assertTrue(
            any(type(handler).__name__ == "_BoundHTTPHandler" for handler in opener.handle_open["http"])
        )


class TestEportalPackageBoundary(TestCase):
    def test_eportal_modules_stay_on_the_standard_library(self):
        root = Path(__file__).parents[1] / "src" / "campusnet_guard" / "eportal"
        for path in root.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                else:
                    continue
                for module in modules:
                    self.assertFalse(module.split(".")[0] in {"requests", "urllib3", "campusnet_guard"})


class TestBackoff(TestCase):
    def test_rejections_pause_and_network_errors_back_off(self):
        policy = backoff.RetryPolicy(base=5, factor=2, cap=30, reject_limit=3, pause=900)
        policy.note_network_failure()
        policy.note_network_failure()
        self.assertEqual(policy.network_delay(), 10)
        policy.note_rejection(100)
        policy.note_rejection(100)
        self.assertFalse(policy.is_paused(100))
        policy.note_rejection(100)
        self.assertTrue(policy.is_paused(100))
        self.assertEqual(policy.remaining_pause(100), 900)
        policy.note_success()
        self.assertFalse(policy.is_paused(1000))
