"""登录结果判定。账号、密码和服务器回复都是合成的测试数据。"""

import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from cyber_lobster import network_login
from cyber_lobster.network_login import PortalCredentials


def _session(raw: bytes, status: int = 200):
    session = MagicMock()
    session.post.return_value.status_code = status
    session.post.return_value.content = raw
    return session


def _login(session):
    creds = PortalCredentials(user_id="u1", password="a" * 256, query_string="qs")
    with patch.object(network_login.time, "sleep"), \
         patch.object(network_login, "detect_query_string", return_value=""):
        return network_login.login(creds, host="portal.invalid", session=session, max_retries=3)


def _json(value, encoding="utf-8"):
    return json.dumps(value, ensure_ascii=False).encode(encoding)


class TestLoginResult(TestCase):
    def test_success_in_utf8_and_gbk(self):
        for encoding in ("utf-8", "gbk"):
            with self.subTest(encoding):
                result = _login(_session(_json({"result": "success", "message": "认证成功"}, encoding)))
                self.assertTrue(result.success)
                self.assertIn("认证成功", result.body)

    def test_rejection_keeps_reason_and_is_not_resubmitted(self):
        for reason in ("用户名或密码错误", "账户余额不足", "在线终端数量超限"):
            with self.subTest(reason):
                session = _session(_json({"result": "fail", "message": reason}, "gbk"))
                result = _login(session)
                self.assertFalse(result.success)
                self.assertEqual(result.error, reason)
                self.assertEqual(session.post.call_count, 1)

    def test_session_retry_does_not_resubmit_rejected_credentials(self):
        session = _session(_json({"result": "fail", "message": "密码错误"}))
        creds = PortalCredentials(user_id="u1", password="a" * 256, query_string="qs")
        with patch.object(network_login, "create_session", return_value=session), \
             patch.object(network_login, "detect_query_string", return_value=""):
            result = network_login.login_with_session_retry(
                creds, host="portal.invalid", max_session_attempts=3)
        self.assertFalse(result.success)
        self.assertEqual(session.post.call_count, 1)

    def test_bom_success(self):
        self.assertTrue(_login(_session(b"\xef\xbb\xbf" + _json({"result": "success"}))).success)

    def test_non_200_rejection_is_not_resubmitted(self):
        session = _session(_json({"result": "fail", "message": "密码错误"}), status=401)
        result = _login(session)
        self.assertTrue(result.rejected)
        self.assertEqual(result.error, "密码错误")
        self.assertEqual(session.post.call_count, 1)

    def test_non_200_never_succeeds_and_never_logs_body(self):
        for raw in (_json({"result": "success"}), b"sentinel-secret-body"):
            with self.subTest(raw=raw), self.assertLogs(network_login.logger, "WARNING") as logs:
                result = _login(_session(raw, status=403))
            self.assertFalse(result.success)
            self.assertIn("403", result.error)
            self.assertNotIn("sentinel", "".join(logs.output) + result.error)

    def test_echoed_password_is_redacted(self):
        session = _session(_json({"result": "fail", "message": "bad " + "a" * 256}))
        with self.assertLogs(network_login.logger, "WARNING") as logs:
            result = _login(session)
        self.assertEqual(result.error, "bad ***")
        self.assertNotIn("a" * 256, "".join(logs.output))

    def test_unrecognised_200_is_not_success(self):
        for raw in (b"<html>login</html>", b"", b"[]", b'"success"', b"{}",
                    b'{"result":null}', b'{"result":false}', b'{"result":[]}'):
            with self.subTest(raw=raw):
                result = _login(_session(raw))
                self.assertFalse(result.success)
                self.assertTrue(result.error)
                self.assertFalse(result.rejected)
