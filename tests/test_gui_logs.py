"""Exercise GUI events with synthetic reports and no Tk window or network."""

import queue
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import MagicMock, patch

from cyber_lobster.network_environment import NetworkEnvironmentReport, SystemProxyStatus
from cyber_lobster.network_login import LoginResult
from cyber_lobster.portal_binding import PortalBindingDiagnosis, PortalRouteInspection

try:
    from cyber_lobster import gui
except ImportError:
    gui = None


def report(*, ready=True, fake_ip=False):
    route = PortalRouteInspection(
        host="portal.invalid", route_interface="utun7", route_is_tun=True,
        bind_supported=ready, bind_interface="en0", fake_ip_detected=fake_ip,
        direct_rule_hint="DOMAIN,portal.invalid,DIRECT",
    )
    return NetworkEnvironmentReport(
        system_proxy=SystemProxyStatus(None, "仅 Windows 系统代理可读取"),
        env_proxy_vars={"HTTP_PROXY": "private-proxy.invalid"},
        suspicious_interfaces=("utun7: flags=8051 mtu 1500 inet6 fe80::1",),
        portal_binding=PortalBindingDiagnosis(route, probe_attempted=True, bind_ready=ready),
    )


@skipIf(gui is None, "tkinter unavailable")
class TestGuiLogs(TestCase):
    def setUp(self):
        self.lines = []
        self.window = SimpleNamespace(
            events=queue.Queue(), status_var=MagicMock(), _log=self.lines.append,
            check_button=MagicMock(), after=MagicMock(), _drain_events=MagicMock(),
            _last_network_lines=(), _checking_network=False,
        )

    def drain(self, *events):
        for event in events:
            self.window.events.put(event)
        gui.CyberLobsterGUI._drain_events(self.window)
        return "\n".join(self.lines)

    def test_screenshot_repeated_success_is_one_short_line(self):
        event = ("network", (True, report()))
        text = self.drain(event, event, event)
        self.assertEqual(len(self.lines), 1)
        self.assertLess(len(text), 45)
        for technical in ("utun", "en0", "inet6", "Windows", "代理", "DIRECT", "flags", "mtu"):
            self.assertNotIn(technical, text)

    def test_online_after_outage_is_reported_again(self):
        online = ("network", (True, None))
        self.drain(online, ("network", (False, report())), online)
        self.assertEqual(self.lines.count(self.lines[0]), 2)

    def test_no_raw_interface_dump_or_rule_on_working_bind_option(self):
        text = self.drain(("network", (False, report())))
        for word in ("private-proxy", "Windows", "inet6", "flags=", "DIRECT", "已直连"):
            self.assertNotIn(word, text)

    def test_portal_cannot_inject_messages_into_success_log(self):
        result = LoginResult(True, status_code=200, body='{"result":"success","message":"private-marker"}')
        self.assertNotIn("private-marker", self.drain(("login", ("验证", result))))

    def test_background_checks_do_not_emit_repeated_success(self):
        account = SimpleNamespace(user_id="u", password="p")
        events = []
        window = SimpleNamespace(
            cfg=SimpleNamespace(get_current_account=lambda: account),
            stop_event=MagicMock(), events=SimpleNamespace(put=events.append),
            timeout_var=SimpleNamespace(get=lambda: 0.1), interval_var=SimpleNamespace(get=lambda: 3),
        )
        window.stop_event.is_set.side_effect = [False] * 12 + [True]
        with patch.object(gui, "check_connectivity", return_value=True) as check, \
             patch.object(gui.time, "sleep"):
            gui.CyberLobsterGUI._watch_loop(window)
        self.assertEqual(check.call_count, 3)
        self.assertEqual(sum(kind == "watch_log" for kind, _ in events), 0)
        self.assertEqual(events.count(("watch_status", True)), 3)

    def test_double_click_starts_only_one_check_and_resets_button(self):
        self.window.cfg = SimpleNamespace(get_current_account=lambda: None)
        self.window.timeout_var = SimpleNamespace(get=lambda: 1)
        with patch.object(gui.threading, "Thread") as worker, \
             patch.object(gui, "check_connectivity", return_value=True), \
             patch.object(gui, "collect_network_environment_report") as report_fn:
            gui.CyberLobsterGUI._check_network_async(self.window)
            gui.CyberLobsterGUI._check_network_async(self.window)
            worker.assert_called_once()
            worker.call_args.kwargs["target"]()
            self.drain()
            report_fn.assert_not_called()
        self.assertFalse(self.window._checking_network)
        self.window.check_button.configure.assert_called_with(state="normal", text="检测网络")

    def test_rejection_no_raw_echo_or_direct(self):
        result = LoginResult(False, rejected=True, error="密码错误 private-marker", body="private-marker")
        text = self.drain(("login", ("测试登录", result)))
        self.assertIn("密码错误", text)
        self.assertNotIn("private-marker", text)
        self.assertNotIn("DIRECT", text)

    def test_fake_ip_rule_only_after_failure(self):
        text = self.drain(("network", (False, report(ready=False, fake_ip=True))))
        self.assertIn("Fake-IP", text)
        self.assertNotIn("DIRECT", text)
        result = LoginResult(False, error="private-marker", direct_rule_hint="DOMAIN,portal.invalid,DIRECT",
                             fake_ip_detected=True)
        text = self.drain(("login", ("测试登录", result)))
        self.assertIn("DOMAIN,portal.invalid,DIRECT", text)
        self.assertNotIn("private-marker", text)
