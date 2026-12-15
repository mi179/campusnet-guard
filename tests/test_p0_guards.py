"""缺认证参数时不提交、被拒绝后停止守护、注销判定。全部为合成数据。"""

import json
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import MagicMock, patch

from cyber_lobster import cli, menu, network_login
from cyber_lobster.constants import EXIT_REJECTED
from cyber_lobster.network_login import PortalCredentials

try:
    from cyber_lobster import gui
except ImportError:  # 没装 Tk 的解释器只跳过图形界面用例
    gui = None


class TestNoQueryStringNoSubmit(TestCase):
    def test_nothing_is_posted_without_query_string(self):
        for password in ("fake-password", "a" * 256):
            with self.subTest(len(password)):
                session = MagicMock()
                with patch.object(network_login, "detect_query_string", return_value=""):
                    result = network_login.login(
                        PortalCredentials(user_id="u1", password=password),
                        host="portal.invalid", session=session)
                self.assertFalse(result.success)
                self.assertFalse(result.rejected)  # 断网时守护要能继续重试
                self.assertIn("queryString", result.error)
                session.post.assert_not_called()

    def _detect(self, status, location):
        with patch.object(network_login.requests.Session, "get",
                          return_value=SimpleNamespace(status_code=status,
                                                       headers={"Location": location})):
            return network_login.detect_query_string()

    def test_detection_requires_redirect_with_portal_parameters(self):
        good = "wlanuserip=192.0.2.7&nasip=192.0.2.1"
        self.assertEqual(self._detect(302, "http://p/eportal/index.jsp?" + good), good)
        self.assertEqual(self._detect(200, "http://p/eportal/index.jsp?" + good), "")
        self.assertEqual(self._detect(302, "https://www.example.com/?from=x"), "")
        self.assertEqual(self._detect(302, "http://p/?wlanuserip="), "")

    def test_referer_uses_only_real_parameters(self):
        for qs in ("wlanuserip=192.0.2.7&nasip=x", "wlanuserip%3D192.0.2.7%26nasip%3Dx"):
            referer = network_login.build_referer(
                "p", PortalCredentials(user_id="u", password="p", query_string=qs))
            self.assertEqual(referer, "http://p/eportal/index.jsp?wlanuserip=192.0.2.7&nasip=x")
        referer.encode("latin-1")


REJECTED = SimpleNamespace(success=False, rejected=True, error="密码错误", body="")
ACCOUNT = SimpleNamespace(user_id="u1", password="pw", service="DX")
CFG = SimpleNamespace(get_current_account=lambda: ACCOUNT)


class TestGuardsStopOnRejection(TestCase):
    def test_cli(self):
        with patch.object(cli, "load_config", return_value=CFG), \
             patch.object(cli, "check_connectivity", return_value=False), \
             patch.object(cli, "login_account", return_value=REJECTED) as login, \
             patch.object(cli.time, "sleep", side_effect=AssertionError("守护没有停下")):
            code = cli.cmd_watch(SimpleNamespace(interval=1, timeout=0.1))
        self.assertEqual(code, EXIT_REJECTED)
        login.assert_called_once()

    def test_menu(self):
        with patch.object(menu, "password_available", return_value=True), \
             patch.object(menu, "check_connectivity", return_value=False), \
             patch.object(menu, "login_account", return_value=REJECTED) as login, \
             patch.object(menu, "_clear_screen"), \
             patch("termios.tcgetattr", side_effect=OSError, create=True), \
             patch("builtins.input", return_value="") as pause, \
             patch.object(menu.time, "sleep", side_effect=AssertionError("守护没有停下")):
            code = menu.run_watch_loop(CFG)
        self.assertEqual(code, EXIT_REJECTED)
        login.assert_called_once()
        pause.assert_called_once()

    @skipIf(gui is None, "tkinter 不可用")
    def test_gui(self):
        events = []
        window = SimpleNamespace(
            stop_event=SimpleNamespace(is_set=lambda: False), cfg=CFG,
            timeout_var=SimpleNamespace(get=lambda: 0.1),
            interval_var=SimpleNamespace(get=lambda: 3),
            events=SimpleNamespace(put=events.append))
        with patch.object(gui, "password_available", return_value=True), \
             patch.object(gui, "check_connectivity", return_value=False), \
             patch.object(gui, "login_account", return_value=REJECTED) as login, \
             patch.object(gui.time, "sleep", side_effect=AssertionError("守护没有停下")):
            gui.CyberLobsterGUI._watch_loop(window)
        login.assert_called_once()
        self.assertEqual([e[0] for e in events], ["watch_log", "watch_error", "watch_stopped"])

    @skipIf(gui is None, "tkinter 不可用")
    def test_gui_does_not_report_recovery_while_offline(self):
        events, stops = [], iter([False, True, True])
        window = SimpleNamespace(
            stop_event=SimpleNamespace(is_set=lambda: next(stops)), cfg=CFG,
            timeout_var=SimpleNamespace(get=lambda: 0.1),
            interval_var=SimpleNamespace(get=lambda: 3),
            events=SimpleNamespace(put=events.append))
        with patch.object(gui, "password_available", return_value=True), \
             patch.object(gui, "check_connectivity", return_value=False), \
             patch.object(gui, "login_account", return_value=SimpleNamespace(success=True)), \
             patch.object(gui.time, "sleep"):
            gui.CyberLobsterGUI._watch_loop(window)
        text = " ".join(str(e[1]) for e in events)
        self.assertNotIn("重连成功", text)
        self.assertIn("外网还没放行", text)


class TestFreshQueryAndNoReplay(TestCase):
    def _submitted(self, detected, saved):
        session = MagicMock()
        session.post.return_value = SimpleNamespace(
            status_code=200, content=b'{"result":"success"}')
        creds = PortalCredentials(user_id="u1", password="a" * 256, query_string=saved)
        with patch.object(network_login, "detect_query_string", return_value=detected):
            self.assertTrue(network_login.login(creds, host="p", session=session).success)
        self.assertEqual(creds.query_string, saved)  # 不改调用方的对象
        self.assertIs(session.post.call_args.kwargs["allow_redirects"], False)
        return session.post.call_args.kwargs["data"]["queryString"]

    def test_fresh_beats_saved_and_saved_is_the_fallback(self):
        self.assertEqual(self._submitted("wlanuserip=new", "wlanuserip=old"), "wlanuserip=new")
        self.assertEqual(self._submitted("", "wlanuserip=old"), "wlanuserip=old")

    def test_unclear_reply_is_not_resubmitted_by_any_retry_loop(self):
        for status in (200, 500, 502, 503, 504):
            with self.subTest(status):
                session = MagicMock()
                session.post.return_value = SimpleNamespace(status_code=status, content=b"<html>")
                with patch.object(network_login, "create_session", return_value=session), \
                     patch.object(network_login, "detect_query_string", return_value=""), \
                     patch.object(network_login.time, "sleep"):
                    result = network_login.login_with_session_retry(
                        PortalCredentials(user_id="u", password="a" * 256, query_string="wlanuserip=1"),
                        host="p", max_session_attempts=3, request_retries=3)
                self.assertFalse(result.success)
                self.assertEqual(session.post.call_count, 1)

    def test_malformed_redirect_falls_back_to_saved_value(self):
        with patch.object(network_login.requests.Session, "get",
                          side_effect=ValueError("Invalid IPv6 URL")):
            self.assertEqual(network_login.detect_query_string(), "")

    def test_transport_never_replays_a_sent_request(self):
        retry = network_login.create_session(3).get_adapter("http://p").max_retries
        self.assertEqual((retry.connect, retry.read, retry.status, retry.other), (3, 0, 0, 0))
        self.assertFalse(retry.status_forcelist)


class TestLogoutResult(TestCase):
    def _logout(self, status, raw):
        session = MagicMock()
        session.post.return_value = SimpleNamespace(status_code=status, content=raw)
        with patch.object(network_login, "create_session", return_value=session):
            result = network_login.logout("portal.invalid")
        self.assertEqual(session.post.call_count, 1)
        return result

    def test_only_confirmed_success_counts(self):
        ok = json.dumps({"result": "success", "message": "下线成功！"}, ensure_ascii=False)
        self.assertTrue(self._logout(200, ok.encode("gbk")).success)
        fail = json.dumps({"result": "fail", "message": "用户已不在线"}, ensure_ascii=False)
        self.assertEqual(self._logout(200, fail.encode()).error, "用户已不在线")
        for status, raw in ((200, b"<html></html>"), (200, b"[]"), (200, b""),
                            (500, ok.encode()), (404, b"nope")):
            with self.subTest(status=status, raw=raw):
                result = self._logout(status, raw)
                self.assertFalse(result.success)
                self.assertTrue(result.error)
