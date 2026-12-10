"""认证服务器公钥检查。密钥和密码都是合成的测试数据。"""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import MagicMock, patch

from cyber_lobster import network_login
from cyber_lobster.network_login import (
    PortalCredentials,
    PublicKeyError,
    rsa_encrypt_password,
    validate_public_key,
)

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

GOOD_N = "c" * 255 + "1"

BAD_KEYS = {
    "exponent_1": (GOOD_N, "1"),
    "exponent_0": (GOOD_N, "0"),
    "exponent_even": (GOOD_N, "10000"),
    "exponent_equals_modulus": (GOOD_N, GOOD_N),
    "modulus_511_bits": ("7" + "f" * 127, "10001"),
    "modulus_even": ("c" * 256, "10001"),
    "modulus_too_long": ("f" * 1025, "10001"),
    "modulus_empty": ("", "10001"),
    "modulus_not_hex": ("z" * 256, "10001"),
    "modulus_0x_prefix": ("0x" + GOOD_N, "10001"),
    "modulus_trailing_newline": (GOOD_N + "\n", "10001"),
    "modulus_not_str": (12345, "10001"),
    "exponent_not_str": (GOOD_N, 65537),
}


class TestValidatePublicKey(TestCase):
    def test_rejects_bad_keys_before_encrypting(self):
        for name, (modulus, exponent) in BAD_KEYS.items():
            with self.subTest(name):
                with self.assertRaises(PublicKeyError):
                    validate_public_key(modulus, exponent)
                with self.assertRaises(PublicKeyError):
                    rsa_encrypt_password("fake-password", modulus, exponent)

    def test_accepts_boundary_keys(self):
        for modulus, exponent in (
            (GOOD_N, "10001"),
            (GOOD_N.upper(), "3"),
            ("8" + "0" * 126 + "1", "10001"),  # 正好 512 位
            ("f" * 1024, "10001"),
        ):
            validate_public_key(modulus, exponent)

    def test_login_sends_no_credentials_when_key_is_rejected(self):
        session = MagicMock()
        response = session.post.return_value
        response.status_code = 200
        response.text = "{}"
        response.json.return_value = {
            "publicKeyModulus": GOOD_N,
            "publicKeyExponent": "1",
        }
        creds = PortalCredentials(user_id="u1", password="fake-password", query_string="qs")

        with patch.object(network_login.time, "sleep"), \
             patch.object(network_login, "detect_query_string", return_value=""):
            result = network_login.login(creds, host="portal.invalid", session=session)

        self.assertFalse(result.success)
        self.assertIn("公钥", result.error)
        self.assertEqual(session.post.call_count, 1)
        self.assertIn("method=pageInfo", session.post.call_args.args[0])

    def test_shared_portal_public_key_fixtures(self):
        portal_dir, skip_reason = _resolve_shared_portal_fixtures()
        if portal_dir is None:
            self.skipTest(skip_reason)

        manifest = json.loads((portal_dir / "manifest.json").read_text(encoding="utf-8"))
        categories = {case["category"] for case in manifest["public_key_cases"]}
        self.assertTrue({"畸形公钥", "e=1 公钥"} <= categories)

        for case in manifest["public_key_cases"]:
            with self.subTest(case=case["id"]):
                raw_bytes = (portal_dir / case["body_file"]).read_bytes()
                raw_text = raw_bytes.decode("utf-8")
                payload = json.loads(raw_text)
                mod = payload.get("publicKeyModulus", "")
                exp = payload.get("publicKeyExponent", "")
                expected = case["expected"]

                if expected["key_valid"]:
                    validate_public_key(mod, exp)
                else:
                    with self.assertRaises(PublicKeyError):
                        validate_public_key(mod, exp)

                session = MagicMock()
                page_resp = SimpleNamespace(
                    status_code=case["status"],
                    text=raw_text,
                    content=raw_bytes,
                    json=lambda p=payload: p,
                )
                login_resp = SimpleNamespace(
                    status_code=200,
                    text='{"result":"success"}',
                    content=b'{"result":"success"}',
                )
                session.post.side_effect = [page_resp, login_resp]
                creds = PortalCredentials(user_id="u1", password="fake-password", query_string="wlanuserip=198.51.100.2")

                with patch.object(network_login.time, "sleep"), \
                     patch.object(network_login, "detect_query_string", return_value=""):
                    result = network_login.login(creds, host="portal.invalid", session=session)

                called_urls = [call.args[0] for call in session.post.call_args_list]
                submitted_login = any("method=login" in u for u in called_urls)

                self.assertEqual(result.success, expected["key_valid"])
                self.assertEqual(submitted_login, expected["submits_credentials"])

    def test_shared_portal_public_key_fixtures_skip_cleanly_with_reason_when_missing(self):
        with patch.dict(os.environ, {ENV_PORTAL_FIXTURES: "/nonexistent/portal-fixtures-dir"}):
            with self.assertRaises(SkipTest) as ctx:
                self.test_shared_portal_public_key_fixtures()
        self.assertIn(ENV_PORTAL_FIXTURES, str(ctx.exception))
