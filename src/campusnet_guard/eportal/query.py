"""门户重定向和 queryString 校验。"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qsl, urlsplit


class QueryError(ValueError):
    """重定向或 queryString 不能用来登录。"""


_JS_REDIRECT = re.compile(
    r"""(?:window\.)?location(?:\.href|\.replace)?\s*(?:=|\()\s*['"]([^'"]+)['"]""",
    re.IGNORECASE,
)


def same_ip(left: str, right: str) -> bool:
    if not left or not right:
        return False
    try:
        return ipaddress.ip_address(left) == ipaddress.ip_address(right)
    except ValueError:
        return left == right


def validate_query(query: str, *, local_ip: str) -> str:
    """query 必须带 wlanuserip，且等于这次登录要用的本机地址。"""
    text = (query or "").strip().lstrip("?")
    if not text:
        raise QueryError("没有 queryString")
    if not local_ip:
        raise QueryError("没有本机地址，无法核对 wlanuserip")
    values = dict(parse_qsl(text, keep_blank_values=True))
    seen = values.get("wlanuserip", "")
    if not same_ip(seen, local_ip):
        raise QueryError(f"wlanuserip {seen or '空'} 和本机地址 {local_ip} 不一致")
    return text


def validate_redirect(location: str, *, portal_host: str, scheme: str, local_ip: str) -> str:
    """只接受与门户同协议、同主机、路径在 /eportal/ 下的重定向。"""
    parsed = urlsplit((location or "").strip())
    if parsed.scheme.lower() != (scheme or "http").lower():
        raise QueryError("重定向协议和门户不一致")
    host = (parsed.hostname or "").lower()
    if host != (portal_host or "").lower():
        raise QueryError("重定向主机和门户不一致")
    if not (parsed.path or "").startswith("/eportal/"):
        raise QueryError("重定向路径不在 /eportal/ 下")
    return validate_query(parsed.query, local_ip=local_ip)


def guarded_js_redirect(html: str) -> str | None:
    """从页面里取出一条疑似跳转。调用方仍要用 validate_redirect 检查。"""
    match = _JS_REDIRECT.search(html or "")
    if not match:
        return None
    return match.group(1).strip() or None
