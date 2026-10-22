"""ePortal 协议：成功不能只看 HTTP 200，重定向和 RSA 要能单独测。"""

from unittest import TestCase

from campusnet_guard.eportal.query import QueryError, guarded_js_redirect, validate_query, validate_redirect
from campusnet_guard.eportal.response import classify_login, decode_body, public_summary
from campusnet_guard.eportal.rsa import RsaError, rsa_encrypt_password

MODULUS = (
    "c7e2b1a4d8f9036712ab44c0e19d77a55b0c3e8f1a6d2947c0b5e8f3174a9c2d"
    "6b1e0f4a8c3d7952e1b6a0f4c8d3927a5e1b0c4f8a6d3927c1e5b0a4f8c3d796"
    "2e1b6a0f4c8d3927a5e1b0c4f8a6d3927c1e5b0a4f8c3d7962e1b6a0f4c8d392"
    "7a5e1b0c4f8a6d3927c1e5b0a4f8c3d7962e1b6a0f4c8d3927a5e1b0c4f8a6d3"
)
VECTORS = {
    "password": "87c2897c60f98465b95c3f3a3a589cadba95bae67c45d9dce1d7858bb82279369066fdf598aa2e317fda3969bb1dd3fb4908770a6ef7e2fede8ff98174f9b51a0d1d578307f788f9655b5999ecb05e4016c6a4036a59c2fae1d096843a7eb2eb4df5b26c95533ec892086f25189046bd465b2efc8bb6c6c75fa87d64b53ea896",
    "校园网": "a5a64a2f8394d0a8d437b291581dd36ca2afc186eb7b45a67f706bf21a18333f86e8055ecea53035d5debb5e72f2d732e01ecbb5b892302e7356028444b6eb98bf766fc473645b055946ccb5b15ef111a40a39c4ff16c46949620753e17cdb7dd926841884f7e11566c529402e0d48c9e646ec4c270f3eb602a4e28de909ff66",
    "a": "6e70c63daa7330f1b62e947d530243188bf9a40b5c8ae96e7513d54abc97913caf055b56cf2d6b06c49dd90fc764f52f0354763ca004d5d273e9eed2ae0155bc3b95af3d5730e219773a68c7aaa9bb3914238a19d505726e5aad8aab270f1bb672db5d950043532ac74b5426afae727b15aa2e3ebf2119fe328c4f00e85c78b8",
    "123456": "38611f2d1e65accabc81e15619a36d7ddd9e9724139aa92f785f50ecb3bded7c3b7f7a5287b8aa4b6330bb302895b9876fd711cb8fbbcaa5eacbacb474d6a59f485c10dbbacfeb82e22ceb061114da6c5391203ef7886dd2ea6563eded1436e2395068ad4da3d4a0a1a3191b9dbc35f2136e5bd359f46cac6d37191a4b0eb2b5",
}


class TestRsaVectors(TestCase):
    def test_frozen_vectors_match_the_portal_script(self):
        for password, cipher in VECTORS.items():
            self.assertEqual(rsa_encrypt_password(password, MODULUS, "10001"), cipher)

    def test_bad_keys_and_long_passwords_are_rejected(self):
        with self.assertRaises(RsaError):
            rsa_encrypt_password("pw", MODULUS, "1")
        with self.assertRaises(RsaError):
            rsa_encrypt_password("pw", "zzzz", "10001")
        with self.assertRaises(RsaError):
            rsa_encrypt_password("pw", "ee", "10001")
        with self.assertRaises(RsaError):
            rsa_encrypt_password("x" * 127, MODULUS, "10001")


class TestLoginClassification(TestCase):
    def test_http_200_with_result_fail_is_not_success(self):
        verdict = classify_login(200, '{"result":"fail","message":"密码错误","userIndex":"secret"}')
        self.assertFalse(verdict.portal_accepted)
        self.assertTrue(verdict.rejected)
        self.assertNotIn("secret", public_summary(verdict))

    def test_result_success_is_only_the_portal_half(self):
        verdict = classify_login(200, '{"result":"success","message":"ok","userIndex":"abc"}')
        self.assertTrue(verdict.portal_accepted)
        self.assertEqual(verdict.user_index, "abc")
        self.assertNotIn("abc", public_summary(verdict))

    def test_utf8_is_tried_before_gb18030(self):
        self.assertEqual(decode_body("密码".encode("utf-8")), "密码")
        self.assertEqual(decode_body("密码".encode("gb18030")), "密码")


class TestRedirectValidation(TestCase):
    def test_location_must_match_portal_host_path_and_local_ip(self):
        location = "http://172.16.54.18/eportal/index.jsp?wlanuserip=10.20.30.40&wlanacname=logic"
        query = validate_redirect(
            location, portal_host="172.16.54.18", scheme="http", local_ip="10.20.30.40",
        )
        self.assertIn("wlanuserip=10.20.30.40", query)

    def test_other_host_other_path_and_ip_mismatch_are_rejected(self):
        with self.assertRaises(QueryError):
            validate_redirect(
                "http://evil.example/eportal/index.jsp?wlanuserip=10.20.30.40",
                portal_host="172.16.54.18", scheme="http", local_ip="10.20.30.40",
            )
        with self.assertRaises(QueryError):
            validate_redirect(
                "http://172.16.54.18/login?wlanuserip=10.20.30.40",
                portal_host="172.16.54.18", scheme="http", local_ip="10.20.30.40",
            )
        with self.assertRaises(QueryError):
            validate_query("wlanuserip=192.168.188.1", local_ip="10.20.30.40")

    def test_js_redirect_is_only_a_candidate(self):
        html = '<script>window.location.href="http://evil.example/eportal/index.jsp?wlanuserip=10.20.30.40";</script>'
        jump = guarded_js_redirect(html)
        self.assertIsNotNone(jump)
        with self.assertRaises(QueryError):
            validate_redirect(jump or "", portal_host="172.16.54.18", scheme="http", local_ip="10.20.30.40")
