"""network 模块回归测试。"""

from unittest import TestCase
from unittest.mock import patch

from cyber_lobster.network import (
    _parse_ping_summary,
    _parse_rtts,
    check_connectivity,
)


class TestPingParsing(TestCase):
    def test_parse_linux_ping_summary(self):
        output = "3 packets transmitted, 2 received, 33% packet loss"
        self.assertEqual(_parse_ping_summary(output, default_sent=3), (3, 2))

    def test_parse_windows_english_ping_summary(self):
        output = "Packets: Sent = 4, Received = 4, Lost = 0 (0% loss)"
        self.assertEqual(_parse_ping_summary(output, default_sent=4), (4, 4))

    def test_parse_windows_chinese_ping_summary(self):
        output = "数据包: 已发送 = 4，已接收 = 3，丢失 = 1 (25% 丢失)"
        self.assertEqual(_parse_ping_summary(output, default_sent=4), (4, 3))

    def test_parse_rtts_across_platforms(self):
        output = "time=12.3 ms time<1ms 时间=18ms"
        self.assertEqual(_parse_rtts(output), [12.3, 0.5, 18.0])


class TestConnectivity(TestCase):
    def test_check_connectivity_requires_successful_probe(self):
        with patch(
            "cyber_lobster.network._probe_connectivity",
            side_effect=[False, False, False, False],
        ):
            self.assertFalse(check_connectivity())

    def test_check_connectivity_succeeds_on_first_valid_probe(self):
        with patch(
            "cyber_lobster.network._probe_connectivity",
            side_effect=[False, True],
        ) as probe:
            self.assertTrue(check_connectivity())
            self.assertEqual(probe.call_count, 2)

    def test_probe_bypasses_env_and_system_proxy_without_following_redirects(self):
        import os
        from urllib.request import ProxyHandler
        from unittest.mock import Mock
        from cyber_lobster import network
        response = Mock()
        response.getcode.return_value = 204
        opener = Mock()
        opener.open.return_value.__enter__ = Mock(return_value=response)
        opener.open.return_value.__exit__ = Mock(return_value=False)
        with patch.dict(os.environ, {"http_proxy": "http://proxy.invalid:8080", "https_proxy": "http://proxy.invalid:8080"}):
            with patch.object(network, "build_opener", return_value=opener) as build:
                self.assertTrue(network._probe_connectivity(network.CHECK_PROBES[0], 1))
        handler = build.call_args.args[0]
        self.assertIsInstance(handler, ProxyHandler)
        self.assertEqual(handler.proxies, {})
        self.assertIs(build.call_args.args[1], network._NoRedirect)

    def test_probe_http200_portal_html_is_offline(self):
        from unittest.mock import MagicMock
        from cyber_lobster import network
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.getcode.return_value = 200
        response.read.return_value = b'<html>campus login</html>'
        with patch.object(network, "build_opener", return_value=opener):
            for probe in network.CHECK_PROBES:
                self.assertFalse(network._probe_connectivity(probe, 1))
