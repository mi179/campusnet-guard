"""登录结果判定。账号、密码和服务器回复都是合成的测试数据。"""

import json
import os
from pathlib import Path
from unittest import SkipTest, TestCase
from unittest.mock import MagicMock, patch

from cyber_lobster import network_login
from cyber_lobster.network_login import PortalCredentials

ENV_PORTAL_FIXTURES = "CAMPUS_PORTAL_FIXTURES"


def _resolve_shared_portal_fixtures() -> tuple[Path | None, str]:
    env_value = os.environ.get(ENV_PORTAL_FIXTURES, "").strip()
    if env_value:
        candidate = Path(env_value).expanduser()
        manifest = candidate / "manifest.json"
        if manifest.is_file():
            return (candidate, "")
        return (
            None,
            f"环境变量 {ENV_PORTAL_FIXTURES} 指向的共享样本不存在: {manifest}",
        )

    repo_root = Path(__file__).resolve().parents[1]
    relative_candidates = (
        repo_root / "../network/ax3000t-campus-delivery/tests/fixtures/portal",
        repo_root / "../ax3000t-campus-delivery/tests/fixtures/portal",
    )
    for rel in relative_candidates:
        resolved = rel.resolve()
        if (resolved / "manifest.json").is_file():
            return (resolved, "")
    checked = ", ".join(str(p) for p in relative_candidates)
    return (
        None,
        f"未找到共享门户样本 manifest.json（已检查相对路径: {checked}；可通过 {ENV_PORTAL_FIXTURES} 指定）",
    )


def _session(raw: bytes, status: int = 200, headers: dict | None = None):
    session = MagicMock()
    session.post.return_value.status_code = status
    session.post.return_value.content = raw
    session.post.return_value.headers = dict(headers or {})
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

    def test_shared_portal_login_fixtures(self):
        portal_dir, skip_reason = _resolve_shared_portal_fixtures()
        if portal_dir is None:
            self.skipTest(skip_reason)

        manifest = json.loads((portal_dir / "manifest.json").read_text(encoding="utf-8"))
        categories = {case["category"] for case in manifest["login_cases"]}
        self.assertTrue({"success", "fail+message", "GBK", "BOM", "200+HTML", "3xx"} <= categories)

        for case in manifest["login_cases"]:
            with self.subTest(case=case["id"]):
                raw = (portal_dir / case["body_file"]).read_bytes()
                session = _session(raw, status=case["status"], headers=case.get("headers"))
                result = _login(session)
                expected = case["expected"]

                self.assertEqual(result.success, expected["accepted"])
                self.assertEqual(result.rejected, expected["explicit_rejection"])
                self.assertEqual(session.post.call_count, 1)
                if expected["accepted"]:
                    self.assertIn(expected["message"], result.body)
                elif expected["explicit_rejection"]:
                    self.assertEqual(result.error, expected["message"])
                else:
                    self.assertTrue(result.error)

    def test_shared_portal_fixtures_skip_cleanly_with_reason_when_missing(self):
        with patch.dict(os.environ, {ENV_PORTAL_FIXTURES: "/nonexistent/portal-fixtures-dir"}):
            with self.assertRaises(SkipTest) as ctx:
                self.test_shared_portal_login_fixtures()
        self.assertIn(ENV_PORTAL_FIXTURES, str(ctx.exception))
