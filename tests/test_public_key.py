"""认证服务器公钥检查。密钥和密码都是合成的测试数据。"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from cyber_lobster import network_login
from cyber_lobster.network_login import (
    PortalCredentials,
    PublicKeyError,
    rsa_encrypt_password,
    validate_public_key,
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
