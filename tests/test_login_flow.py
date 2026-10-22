"""登录客户端：200 不是成功，注销带 userIndex，失败时带上路况说明。"""

import json
from unittest import TestCase

from campusnet_guard.network_login import PortalCredentials, login, login_with_session_retry, logout
from campusnet_guard.netpath import PathChoice

MODULUS = (
    "c7e2b1a4d8f9036712ab44c0e19d77a55b0c3e8f1a6d2947c0b5e8f3174a9c2d"
    "6b1e0f4a8c3d7952e1b6a0f4c8d3927a5e1b0c4f8a6d3927c1e5b0a4f8c3d796"
    "2e1b6a0f4c8d3927a5e1b0c4f8a6d3927c1e5b0a4f8c3d7962e1b6a0f4c8d392"
    "7a5e1b0c4f8a6d3927c1e5b0a4f8c3d7962e1b6a0f4c8d3927a5e1b0c4f8a6d3"
)


class Response:
    def __init__(self, status, payload, headers=None):
        self.status_code = status
        self._payload = payload
        self.content = json.dumps(payload).encode("utf-8")
        self.headers = headers or {}
        self.text = self.content.decode("utf-8")

    def json(self):
        return self._payload


class Session:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []
        self.trust_env = True
        self.headers = {}

    def post(self, url, data=None, timeout=None, verify=True):
        self.calls.append((url, data, verify))
        return self.pages.pop(0)


def _path():
    return PathChoice(
        source_ip="10.20.30.40",
        interface="WLAN",
        portal_ip="172.16.54.18",
        reachable=True,
        lines=["登录将从 WLAN 的地址 10.20.30.40 发出。"],
    )


def _creds():
    return PortalCredentials(
        user_id="20240000000",
        password="password",
        service="DX",
        query_string="wlanuserip=10.20.30.40&wlanacname=logic",
    )


class TestLoginFlow(TestCase):
    def test_http_200_fail_does_not_succeed_or_log_user_index(self):
        session = Session([
            Response(200, {"publicKeyExponent": "10001", "publicKeyModulus": MODULUS}),
            Response(200, {"result": "fail", "message": "密码错误", "userIndex": "secret-index"}),
        ])
        result = login(_creds(), host="172.16.54.18", session=session, path=_path(), probe=lambda **_k: True)
        self.assertFalse(result.success)
        self.assertTrue(result.rejected)
        self.assertNotIn("secret-index", result.error)
        self.assertNotIn("secret-index", result.body)
        self.assertEqual(result.code, "rejected")

    def test_success_requires_probe_and_keeps_user_index_off_the_body(self):
        session = Session([
            Response(200, {"publicKeyExponent": "10001", "publicKeyModulus": MODULUS}),
            Response(200, {"result": "success", "message": "ok", "userIndex": "idx-1"}),
        ])
        result = login(_creds(), host="172.16.54.18", session=session, path=_path(), probe=lambda **_k: True)
        self.assertTrue(result.success)
        self.assertEqual(result.user_index, "idx-1")
        self.assertNotIn("idx-1", result.body)
        self.assertIn("success", result.body)

    def test_portal_success_without_204_is_not_saved_as_success(self):
        session = Session([
            Response(200, {"publicKeyExponent": "10001", "publicKeyModulus": MODULUS}),
            Response(200, {"result": "success", "message": "ok", "userIndex": "idx-1"}),
        ])
        result = login(_creds(), host="172.16.54.18", session=session, path=_path(), probe=lambda **_k: False)
        self.assertFalse(result.success)
        self.assertEqual(result.code, "unconfirmed")

    def test_unreachable_physical_path_explains_without_posting(self):
        session = Session([])
        blocked = PathChoice(
            reachable=False,
            fake_ip=True,
            lines=["到 172.16.54.18 的路由经过虚拟网卡 Meta。", "没有一块物理网卡能连上门户。"],
        )
        result = login(_creds(), session=session, path=blocked)
        self.assertFalse(result.success)
        self.assertEqual(result.code, "route")
        self.assertIn("Meta", result.error)
        self.assertEqual(session.calls, [])

    def test_rejection_is_not_retried(self):
        session = Session([
            Response(200, {"publicKeyExponent": "10001", "publicKeyModulus": MODULUS}),
            Response(200, {"result": "fail", "message": "密码错误"}),
        ])
        result = login_with_session_retry(
            _creds(), session=session, path=_path(), probe=lambda **_k: True, max_session_attempts=3,
        )
        self.assertTrue(result.rejected)
        self.assertEqual(len(session.calls), 2)

    def test_logout_sends_user_index_and_checks_result(self):
        session = Session([
            Response(200, {"result": "success", "message": "已下线"}),
        ])
        result = logout(
            host="172.16.54.18",
            user_index="idx-1",
            session=session,
            path=_path(),
        )
        self.assertTrue(result.success)
        url, data, _verify = session.calls[0]
        self.assertIn("method=logout", url)
        self.assertEqual(data["userIndex"], "idx-1")
        self.assertNotIn("drcom", url)
