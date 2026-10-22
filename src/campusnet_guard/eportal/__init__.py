"""Ruijie ePortal 协议核心。只使用标准库。

OpenWrt 包以后可以把整个 `eportal` 目录原样拷走。这里不做 HTTP，
也不读取桌面端的配置、路由或图形界面。
"""

from .backoff import RetryPolicy
from .query import QueryError, guarded_js_redirect, validate_query, validate_redirect
from .response import PortalVerdict, classify_login, decode_body, public_summary
from .rsa import RsaError, rsa_encrypt_password

__all__ = [
    "PortalVerdict",
    "QueryError",
    "RetryPolicy",
    "RsaError",
    "classify_login",
    "decode_body",
    "guarded_js_redirect",
    "public_summary",
    "rsa_encrypt_password",
    "validate_query",
    "validate_redirect",
]
