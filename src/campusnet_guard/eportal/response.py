"""门户响应的解码、分类。日志只保留 result 和 message。"""

from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class PortalVerdict:
    portal_accepted: bool
    rejected: bool
    result: str = ""
    message: str = ""
    user_index: str = ""


def decode_body(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def parse_body(body: str) -> dict:
    if not body:
        return {}
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def classify_login(status: int | None, body: str) -> PortalVerdict:
    """HTTP 200 本身不是成功。必须看到 result=success。"""
    if status != 200:
        return PortalVerdict(False, False, "", f"HTTP {status}" if status else "没有 HTTP 响应")
    data = parse_body(body)
    result = str(data.get("result", "")).strip()
    message = str(data.get("message", "")).strip()
    user_index = str(data.get("userIndex", "") or "")
    lowered = result.lower()
    if lowered == "success":
        return PortalVerdict(True, False, result, message, user_index)
    if lowered in {"fail", "failed", "error"}:
        return PortalVerdict(False, True, result, message, "")
    if not data:
        return PortalVerdict(False, False, "", "门户响应不是 JSON")
    return PortalVerdict(False, False, result, message or "门户没有返回 result=success")


def classify_logout(status: int | None, body: str) -> PortalVerdict:
    return classify_login(status, body)


def public_summary(verdict: PortalVerdict) -> str:
    return json.dumps(
        {"result": verdict.result, "message": verdict.message},
        ensure_ascii=False,
    )
