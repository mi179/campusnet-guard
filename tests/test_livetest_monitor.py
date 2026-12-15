"""实机测试监控（scripts/livetest/monitor.py）的解析、打码与总结。"""

import importlib.util
import json
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "livetest" / "monitor.py"
_spec = importlib.util.spec_from_file_location("livetest_monitor", _PATH)
mon = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mon)

ROUTE = """   route to: 172.16.54.18
destination: 128.0.0.0
    gateway: 172.18.0.1
  interface: utun4
      flags: <UP,GATEWAY,DONE,STATIC,PRCLONING>
"""

IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en5: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 10.20.30.40 netmask 0xffffff00 broadcast 10.20.30.255
\tstatus: active
en0: flags=8822<BROADCAST,SMART,SIMPLEX,MULTICAST> mtu 1500
\tstatus: inactive
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 9000
\tinet 172.18.0.1 --> 172.18.0.1 netmask 0xfffffffc
"""

NETSTAT_IB = """Name       Mtu   Network       Address            Ipkts Ierrs     Ibytes    Opkts Oerrs     Obytes  Coll
en5        1500  <Link#14>   aa:bb:cc:dd:ee:ff   1000     0     500000      900     0     400000     0
en5        1500  10.20.30    10.20.30.40         1000     -     500000      900     -     400000     -
utun4      9000  <Link#21>                       50     0      7000       60     0       8000     0
"""

NETSTAT_TCP = """Active Internet connections (including servers)
Proto Recv-Q Send-Q  Local Address          Foreign Address        (state)
tcp4       0      0  10.20.30.40.54321      172.16.54.18.80        TIME_WAIT
tcp4       0      0  172.18.0.1.54400       172.16.54.18.80        ESTABLISHED
tcp6       0      0  fe80::1%en5.5000       2001:db8::18.80        SYN_SENT
"""


class TestParsers(unittest.TestCase):
    def test_route_get(self):
        r = mon.parse_route_get(ROUTE)
        self.assertEqual(r["interface"], "utun4")
        self.assertEqual(r["gateway"], "172.18.0.1")

    def test_ifconfig(self):
        ifs = mon.parse_ifconfig(IFCONFIG)
        self.assertEqual(ifs["en5"]["inet"], ["10.20.30.40"])
        self.assertTrue(ifs["en5"]["up"])
        self.assertFalse(ifs["en0"]["up"])
        self.assertEqual(ifs["en0"]["status"], "inactive")
        self.assertEqual(ifs["utun4"]["inet"], ["172.18.0.1"])

    def test_netstat_ib_uses_link_row_only(self):
        c = mon.parse_netstat_ib(NETSTAT_IB)
        self.assertEqual(c["en5"], (500000, 400000))
        self.assertEqual(c["utun4"], (7000, 8000))  # 没有 MAC 地址列也能解析

    def test_netstat_tcp(self):
        conns = mon.parse_netstat_tcp(NETSTAT_TCP)
        self.assertEqual(conns[0], ("10.20.30.40", 54321, "172.16.54.18", 80, "TIME_WAIT"))
        self.assertEqual(conns[1][0], "172.18.0.1")
        self.assertEqual(conns[2][2], "2001:db8::18")

    def test_iface_for_ip_and_fake_ip(self):
        ifs = mon.parse_ifconfig(IFCONFIG)
        self.assertEqual(mon.iface_for_ip(ifs, "10.20.30.40"), "en5")
        self.assertEqual(mon.iface_for_ip(ifs, "172.18.0.1"), "utun4")
        self.assertEqual(mon.iface_for_ip(ifs, "9.9.9.9"), "?")
        self.assertTrue(mon.is_fake_ip("198.18.7.129"))
        self.assertTrue(mon.is_fake_ip("198.19.255.1"))
        self.assertFalse(mon.is_fake_ip("198.20.0.1"))

    def test_classify_probe(self):
        host = "172.16.54.18"
        self.assertEqual(mon.classify_probe(302, f"http://{host}/eportal/index.jsp?wlanuserip=1.2.3.4", host),
                         "redirect_to_portal")
        self.assertEqual(mon.classify_probe(302, "http://x.example/", host), "redirect_other")
        self.assertEqual(mon.classify_probe(200, "", host), "reachable")
        self.assertEqual(mon.classify_probe(None, "", host), "error")


class TestMask(unittest.TestCase):
    def test_masks_user_and_tokens(self):
        text = ('登录 172.16.54.18 - 20250001 ok {"userIndex":"6162636465666768696a6b6c6d6e6f70","x":1} '
                "queryString=wlanuserip=1.2.3.4&nasip=5.6.7.8 JSESSIONID=ABCDEF123")
        out = mon.mask_text(text, ("20250001",))
        self.assertNotIn("20250001", out)
        self.assertNotIn("6162636465666768696a6b6c6d6e6f70", out)
        self.assertNotIn("wlanuserip=1.2.3.4", out)
        self.assertNotIn("ABCDEF123", out)

    def test_redact_location_keeps_only_param_names(self):
        loc = "http://172.16.54.18/eportal/index.jsp?wlanuserip=10.1.2.3&nasip=9.9.9.9"
        out = mon.redact_location(loc)
        self.assertIn("wlanuserip", out)
        self.assertNotIn("10.1.2.3", out)

    def test_mask_obj_nested(self):
        out = mon.mask_obj({"a": ["id=20250001"], "b": {"c": "20250001"}}, ("20250001",))
        self.assertNotIn("20250001", str(out))


class TestGateway(unittest.TestCase):
    def test_no_gateway_no_requests(self):
        with patch.object(mon, "gateway_interfaces", return_value=[]), patch.object(mon, "raw_get") as get:
            self.assertIsNone(mon.detect_gateway("172.16.54.18", 80, "test.invalid"))
            get.assert_not_called()

    def test_exact_portal_host_only(self):
        with patch.object(mon, "gateway_interfaces", return_value=[("en0", "en0")]), \
             patch.object(mon.socket, "gethostbyname", return_value="192.0.2.1"), \
             patch.object(mon, "raw_get") as get:
            for hostname, accepted in [("172.16.54.18.invalid", False), ("172.16.54.18", True)]:
                get.side_effect = [{"status": 200}, {"status": 302,
                                   "location": f"http://{hostname}/eportal/index.jsp?wlanuserip=1"}]
                self.assertEqual(bool(mon.detect_gateway("172.16.54.18", 80, "test.invalid")), accepted)

    def test_windows_physical_gateway_and_index(self):
        wifi = dict(name="Wi-Fi", physical=True, tun=False, inet=["192.0.2.12"], index=7, gateway="192.0.2.1")
        tun = dict(wifi, name="Wintun", physical=False, tun=True, index=33)
        with patch.object(mon.sys, "platform", "win32"), \
             patch.object(mon, "windows_snapshot", return_value={"items": [tun, wifi]}), \
             patch.object(mon, "raw_get", return_value={"status": 200, "marker": True}) as get:
            self.assertEqual(mon.detect_gateway("172.16.54.18", 80, "test.invalid")[0], "Wi-Fi")
            self.assertEqual(get.call_args.kwargs["bound_if"], 7)
        events = [{"t": "1", "kind": "ifaces", "value": {"Wi-Fi": wifi}}]
        app = [{"t": "2", "kind": "app_request", "source": "192.0.2.12", "op": "login",
                "bound": "#7", "mode": "bound"}]
        self.assertIn("源网卡=Wi-Fi  内核绑定=Wi-Fi", mon.build_summary(events, [], "test", app))

    def test_windows_wait_cancel_saves_result_before_gui(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "session"

            def cancel(monitor):
                self.assertTrue((directory / "events.jsonl").is_file())
                self.assertIn("等待校园网", (directory / "summary.txt").read_text(encoding="utf-8"))
                monitor.stop.set()
                return None

            with patch.object(mon.sys, "platform", "win32"), patch.object(mon.signal, "signal"), \
                 patch.object(mon, "wait_for_gateway", side_effect=cancel), \
                 patch.object(mon.subprocess, "Popen") as launch, patch("builtins.print"):
                self.assertEqual(mon.main(["--out", str(directory), "--no-prompt", "--wait-gateway",
                                           "--launch-source"]), 0)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0][0], "explorer.exe")
            with ZipFile(next(Path(temp).glob("CampusNet-*.zip"))) as archive:
                self.assertIn("未启动", archive.read("summary.txt").decode())

    def test_no_gateway_records_reason(self):
        messages = []
        with patch.object(mon, "gateway_interfaces", return_value=[]):
            mon.detect_gateway("test.invalid", 80, "test.invalid", progress=messages.append)
        self.assertIn("物理网卡", messages[0])

    def test_windows_v4_reversed_index_only_resolves_when_unique(self):
        snapshot = {"WLAN": {"index": 22, "inet": ["192.0.2.8"]}}
        events = [{"t": "1", "kind": "ifaces", "value": snapshot}]
        app = [{"t": "2", "kind": "app_request", "source": "192.0.2.8", "op": "login",
                "bound": "#369098752", "mode": "bound"}]
        self.assertIn("内核绑定=WLAN", mon.build_summary(events, [], "test", app))
        snapshot["Other"] = {"index": 369098752, "inet": []}
        self.assertIn("内核绑定=未知", mon.build_summary(events, [], "test", app))

    def test_result_zip_excludes_unrelated_files(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp) / "run"
            d.mkdir()
            for name in ("events.jsonl", "summary.txt", "config.json", "app-events.jsonl", "app.log"):
                (d / name).touch()
            with ZipFile(mon.package_results(d)) as archive:
                self.assertEqual(set(archive.namelist()), {"summary.txt", "events.jsonl", "app-events.jsonl"})


class TestSummary(unittest.TestCase):
    def test_app_evidence_does_not_depend_on_netstat_or_later_interface_changes(self):
        events = [
            {"t": "10:00:00", "kind": "ifaces", "value": {"en0": {"inet": ["192.0.2.7"]}}},
            {"t": "10:00:02", "kind": "ifaces", "value": {"utun7": {"inet": ["192.0.2.7"]}}},
        ]
        app = [
            {"t": "10:00:01", "kind": "app_request", "op": "login", "source": "192.0.2.7",
             "bound": "en0", "mode": "bound"},
            {"t": "10:00:01", "kind": "app_result", "outcome": "success", "status": 200},
        ]
        report = mon.build_summary(events, [], "test", app)
        self.assertIn("登录请求  源网卡=en0  内核绑定=en0", report)
        self.assertIn("门户确认成功 HTTP 200", report)
        self.assertNotIn("源网卡=utun7", report)

    def test_skipped_probe_and_no_login_are_not_failures_or_proof(self):
        events = [{"t": "1", "kind": "probe", "http_class": "reachable"},
                  {"t": "2", "kind": "probe", "portal_bound": {"ok": True}}]
        text = mon.build_summary(events, [], "test")
        self.assertIn("成功 1/1 次，未执行 1 次", text)
        self.assertIn("没有记录到 App 登录请求", text)
        self.assertNotIn("门户确认成功", text)

    def test_checkpoint_and_shutdown_recover_structured_events(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            monitor = mon.Monitor(path, "test", 80, "test", 1, ())
            monitor.emit("ifaces", value={"utun7": {"inet": ["192.0.2.2"]}})
            checkpoint = monitor.write_summary([])
            self.assertTrue(checkpoint.exists())
            event = {"t": "23:59:59.999", "kind": "app_request", "op": "login",
                     "mode": "connect_failed", "bound": "-", "source": "192.0.2.2"}
            (path / "app-events.jsonl").write_text(json.dumps(event) + '\n{"partial":')
            text = monitor.finish().read_text(encoding="utf-8")
            self.assertIn("内核绑定=未绑定", text)
            self.assertIn("绑定建连失败后回退", text)
            self.assertNotIn("门户确认成功", text)
            monitor.emit("probe")  # late result after close
            self.assertFalse((path / "summary.tmp").exists())

    def test_counts_connections_by_iface_and_ignores_own_probe_ports(self):
        events = [
            {"t": "10:00:00.000", "kind": "ifaces",
             "value": {"en5": {"inet": ["10.20.30.40"], "tun": False},
                       "utun4": {"inet": ["172.18.0.1"], "tun": True}}},
            {"t": "10:00:01.000", "kind": "state", "what": "到认证服务器的出口网卡", "value": "utun4"},
            {"t": "10:00:02.000", "kind": "probe", "ports": [50000], "dns_fake": True,
             "portal_plain": {"ok": True}, "portal_bound": {"ok": True}, "http_class": "redirect_to_portal"},
            {"t": "10:00:03.000", "kind": "conn", "local_ip": "10.20.30.40", "local_port": 50000,
             "remote": "172.16.54.18:80", "state": "TIME_WAIT", "iface": "en5"},  # 监控自己的
            {"t": "10:00:04.000", "kind": "conn", "local_ip": "10.20.30.40", "local_port": 50001,
             "remote": "172.16.54.18:80", "state": "ESTABLISHED", "iface": "en5"},
            {"t": "10:00:05.000", "kind": "conn", "local_ip": "172.18.0.1", "local_port": 50002,
             "remote": "172.16.54.18:80", "state": "ESTABLISHED", "iface": "utun4"},
            {"t": "10:00:06.000", "kind": "probe_flip", "from": "redirect_to_portal", "to": "reachable"},
        ]
        counters = [{"t": "10:00:04.000", "d": {"en5": [100, 200], "utun4": [5, 6]}}]
        text = mon.build_summary(events, counters, "172.16.54.18")
        self.assertIn("en5（物理/其它）: 1 条", text)
        self.assertIn("utun4（TUN）: 1 条", text)
        self.assertIn("redirect_to_portal → reachable", text)
        self.assertIn("Fake-IP(198.18.0.0/15): 1/1", text)
        self.assertIn("en5: 收 100  发 200", text)

    def test_empty_events(self):
        self.assertIn("没有记录", mon.build_summary([], [], "h"))


if __name__ == "__main__":
    unittest.main()
