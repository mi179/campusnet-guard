"""诊断先给一行大白话，细节收在「技术细节」后面。"""

from unittest import TestCase

from campusnet_guard.netpath import Adapter, Route, choose_path

PORTAL = "172.16.54.18"
BANNED = ("wlanuserip", "路由", "源地址")


def _plain(text: str) -> str:
    head, marker, _rest = text.partition("\n技术细节\n")
    if not marker:
        raise AssertionError("缺少技术细节")
    return head


def _notes(text: str) -> list[str]:
    return [line for line in _plain(text).splitlines()[1:] if line.strip()]


class TestPlainShape(TestCase):
    def assertPlain(self, text: str, headline: str) -> None:
        plain = _plain(text)
        self.assertTrue(text.startswith(headline + "\n"), text)
        for word in BANNED:
            self.assertNotIn(word, plain)
        self.assertLessEqual(len(_notes(text)), 3)
        self.assertIn("\n技术细节\n", text)

    def test_cable_login_is_fine_even_when_singbox_is_present(self):
        choice = choose_path(
            adapters=[
                Adapter("以太网", ("10.1.2.15",), "physical", "Realtek PCIe GbE"),
                Adapter("singbox_tun", ("172.18.0.1",), "virtual", "sing-tun Tunnel"),
                Adapter("VirtualBox Host-Only Network", ("192.168.56.1",), "virtual", "VirtualBox"),
            ],
            routes=[
                Route("128.0.0.0", 1, "172.18.0.2", "singbox_tun", "172.18.0.1", 0),
                Route("0.0.0.0", 0, "10.1.2.1", "以太网", "10.1.2.15", 25),
            ],
            portal_host=PORTAL,
            connect=lambda source, _dest, _port: source == "10.1.2.15",
        )
        text = "\n".join(choice.lines)
        self.assertTrue(choice.reachable)
        self.assertEqual(choice.source_ip, "10.1.2.15")
        self.assertPlain(text, "✅ 一切正常：登录走网线，sing-box、VirtualBox 的虚拟网卡没有挡路")
        self.assertIn("登录从网线（以太网）发出。", text)
        self.assertIn("sing-box", _plain(text))
        self.assertIn("VirtualBox", _plain(text))
        self.assertIn("172.18.0.2", text.split("\n技术细节\n", 1)[1])

    def test_wifi_login_is_fine_with_meta(self):
        choice = choose_path(
            adapters=[
                Adapter("WLAN", ("10.20.30.40",), "physical", "Intel"),
                Adapter("Meta", ("198.18.0.1",), "virtual", "Meta Tunnel"),
            ],
            routes=[Route("0.0.0.0", 0, "198.18.0.2", "198.18.0.1", "198.18.0.1", 0)],
            portal_host=PORTAL,
            connect=lambda source, _dest, _port: source == "10.20.30.40",
        )
        text = "\n".join(choice.lines)
        self.assertPlain(text, "✅ 一切正常：登录走 Wi-Fi，mihomo 的虚拟网卡没有挡路")
        self.assertIn("登录从 Wi-Fi（WLAN）发出。", _plain(text))
        self.assertNotIn("strict_route", text)

    def test_plain_success_without_virtual_adapters(self):
        choice = choose_path(
            adapters=[Adapter("以太网", ("10.1.2.15",), "physical")],
            routes=[Route("0.0.0.0", 0, "10.1.2.1", "以太网", "10.1.2.15", 10)],
            portal_host=PORTAL,
            connect=lambda source, _dest, _port: source == "10.1.2.15",
        )
        text = "\n".join(choice.lines)
        self.assertPlain(text, "✅ 一切正常：登录走网线，代理和虚拟网卡没有挡路")
        self.assertIn("能打开登录页。", _plain(text))

    def test_singbox_strict_route_tells_the_two_steps(self):
        choice = choose_path(
            adapters=[
                Adapter("以太网", ("10.1.2.15",), "physical", "Realtek"),
                Adapter("singbox_tun", ("172.18.0.1",), "virtual", "sing-tun Tunnel"),
            ],
            routes=[Route("128.0.0.0", 1, "172.18.0.2", "singbox_tun", "172.18.0.1", 0)],
            portal_host=PORTAL,
            connect=lambda *_args: False,
        )
        text = "\n".join(choice.lines)
        self.assertFalse(choice.reachable)
        self.assertPlain(text, "❌ sing-box 的 TUN 把登录页拦了，按下面两步做")
        plain = _plain(text)
        self.assertIn("第一步", plain)
        self.assertIn("第二步", plain)
        self.assertNotIn("strict_route", plain)
        detail = text.split("\n技术细节\n", 1)[1]
        self.assertIn("strict_route", detail)
        self.assertIn('route_exclude_address: ["172.16.0.0/12","10.0.0.0/8"]', detail)
        self.assertIn("tun.route-exclude-address", detail)
        self.assertIn("IP-CIDR,172.16.54.18/32,DIRECT,no-resolve", detail)
        self.assertIn("不会执行", detail)

    def test_no_physical_adapter(self):
        choice = choose_path(
            adapters=[Adapter("singbox_tun", ("172.18.0.1",), "virtual", "sing-tun")],
            routes=[Route("0.0.0.0", 0, "172.18.0.2", "singbox_tun", "172.18.0.1", 0)],
            portal_host=PORTAL,
            connect=lambda *_args: True,
        )
        text = "\n".join(choice.lines)
        self.assertFalse(choice.reachable)
        self.assertPlain(text, "❌ 没有找到能上网的网卡")
        self.assertIn("请先连上校园网。", _plain(text))

    def test_portal_does_not_answer(self):
        choice = choose_path(
            adapters=[
                Adapter("WLAN", ("10.20.30.40",), "physical"),
                Adapter("Meta", ("198.18.0.1",), "virtual", "Meta Tunnel"),
            ],
            routes=[
                Route("0.0.0.0", 0, "198.18.0.2", "198.18.0.1", "198.18.0.1", 0),
                Route("0.0.0.0", 0, "10.20.30.1", "10.20.30.40", "10.20.30.40", 35),
            ],
            portal_host=PORTAL,
            connect=lambda *_args: False,
        )
        text = "\n".join(choice.lines)
        self.assertPlain(text, "❌ 连不上登录页")
        self.assertIn("Wi-Fi（WLAN）", _plain(text))
        self.assertNotIn("strict_route", text)
        self.assertIn("没有一块物理网卡能连上门户", text.split("\n技术细节\n", 1)[1])

    def test_hostname_replaced_by_fake_address(self):
        choice = choose_path(
            adapters=[Adapter("以太网", ("10.1.2.15",), "physical")],
            routes=[],
            portal_host="portal.example.edu",
            resolved=["198.18.0.5"],
            connect=lambda *_args: True,
        )
        text = "\n".join(choice.lines)
        self.assertTrue(choice.fake_ip)
        self.assertPlain(text, "❌ 登录页的网址被代理换掉了")
        self.assertIn("198.18.0.5", text.split("\n技术细节\n", 1)[1])

    def test_typed_fake_address_is_rejected(self):
        choice = choose_path(
            adapters=[Adapter("以太网", ("10.1.2.15",), "physical")],
            routes=[],
            portal_host="198.18.0.8",
            connect=lambda *_args: True,
        )
        text = "\n".join(choice.lines)
        self.assertPlain(text, "❌ 填写的地址不是学校的登录页")
        self.assertIn("假地址", _plain(text))

    def test_hostname_has_no_address(self):
        choice = choose_path(
            adapters=[Adapter("以太网", ("10.1.2.15",), "physical")],
            routes=[],
            portal_host="portal.example.edu",
            resolved=[],
            connect=lambda *_args: True,
        )
        text = "\n".join(choice.lines)
        self.assertPlain(text, "❌ 找不到登录页的地址")
        self.assertIn("数字地址", _plain(text))
