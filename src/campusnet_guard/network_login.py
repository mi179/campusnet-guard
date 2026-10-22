"""桌面端 ePortal 登录。协议规则在 eportal 包里，这里只负责 HTTP。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from campusnet_guard.constants import DEFAULT_HOST, DEFAULT_SERVICE
from campusnet_guard.eportal.query import QueryError, guarded_js_redirect, validate_query, validate_redirect
from campusnet_guard.eportal.response import (
    classify_login,
    classify_logout,
    decode_body,
    public_summary,
)
from campusnet_guard.eportal.rsa import RsaError, rsa_encrypt_password
from campusnet_guard.netpath import PathChoice, collect_host_path
from campusnet_guard.network import assess_connectivity

logger = logging.getLogger("campusnet-guard.login")

DEFAULT_TIMEOUT = 10
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/148.0.0.0 Safari/537.36 Edg/148.0.0.0"
)
ProbeFunc = Callable[..., object]


@dataclass
class PortalCredentials:
    user_id: str
    password: str
    service: str = DEFAULT_SERVICE
    query_string: str = ""
    operator_pwd: str = ""
    operator_user_id: str = ""
    validcode: str = ""
    password_encrypt: bool = True
    scheme: str = "http"
    user_index: str = ""


@dataclass
class LoginResult:
    success: bool
    status_code: Optional[int] = None
    body: str = ""
    error: str = ""
    rejected: bool = False
    user_index: str = ""
    code: str = ""
    message: str = ""


class _SourceAdapter(HTTPAdapter):
    def __init__(self, source_ip: str, **kwargs) -> None:
        self._source_ip = source_ip
        super().__init__(**kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        kwargs["source_address"] = (self._source_ip, 0)
        super().init_poolmanager(connections, maxsize, block, **kwargs)


def split_origin(host: str, scheme: str = "http") -> tuple[str, str, int]:
    text = (host or "").strip()
    chosen = scheme or "http"
    if "://" in text:
        parsed = urlsplit(text)
        chosen = parsed.scheme or chosen
        text = parsed.hostname or text
        port = parsed.port or (443 if chosen == "https" else 80)
        return chosen, text, port
    if ":" in text and text.count(":") == 1 and text.split(":", 1)[1].isdigit():
        name, raw_port = text.split(":", 1)
        return chosen, name, int(raw_port)
    return chosen, text, 443 if chosen == "https" else 80


def create_session(source_ip: str = "", retries: int = 0) -> requests.Session:
    session = requests.Session()
    # TUN 不看 HTTP_PROXY。trust_env 只去掉环境代理；源地址绑定另外做。
    session.trust_env = False
    session.headers.update({
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    })
    retry = Retry(
        total=retries,
        connect=retries,
        read=0,
        status=retries,
        backoff_factor=0.2,
        status_forcelist=[502, 503, 504],
        allowed_methods=["POST", "GET"],
    )
    adapter: HTTPAdapter
    if source_ip:
        adapter = _SourceAdapter(source_ip, max_retries=retry)
    else:
        adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def _origin(scheme: str, host: str) -> str:
    return f"{scheme}://{host}"


def _failure(message: str, *, code: str, rejected: bool = False, status: int | None = None) -> LoginResult:
    logger.info("登录未完成 code=%s message=%s", code, message.splitlines()[0][:160])
    return LoginResult(success=False, status_code=status, error=message, rejected=rejected, code=code, message=message)


def detect_query_string(
    session: requests.Session,
    *,
    portal_host: str,
    scheme: str,
    local_ip: str,
    timeout: int = 5,
) -> str:
    response = session.get("http://www.gstatic.com/generate_204", timeout=timeout, allow_redirects=False)
    location = response.headers.get("Location", "")
    if location:
        return validate_redirect(location, portal_host=portal_host, scheme=scheme, local_ip=local_ip)
    if response.status_code == 204:
        raise QueryError("现在已经能直接上网，门户没有返回认证地址。请先注销后再验证账号。")
    html = decode_body(response.content)
    jump = guarded_js_redirect(html)
    if jump:
        return validate_redirect(jump, portal_host=portal_host, scheme=scheme, local_ip=local_ip)
    raise QueryError("门户没有用 Location 返回 /eportal/ 重定向，也没有可用的 queryString。")


def _post_form(session: requests.Session, url: str, data: dict, timeout: int):
    return session.post(url, data=data, timeout=timeout, verify=True)


def login(
    creds: PortalCredentials,
    host: str = DEFAULT_HOST,
    referer: str = "",
    session: requests.Session | None = None,
    max_retries: int = 0,
    timeout: int = DEFAULT_TIMEOUT,
    path: PathChoice | None = None,
    probe: ProbeFunc | None = None,
) -> LoginResult:
    """登录一次。密码错误不重试。HTTP 200 且 result=success 之后还要探测 204。"""
    scheme, portal_host, port = split_origin(host, creds.scheme)
    choice = path if path is not None else collect_host_path(portal_host, port)
    if not choice.reachable or not choice.source_ip:
        text = "\n".join(choice.lines)
        return _failure(text or "没有可用的物理网卡", code="route")

    own_session = session is None
    if own_session:
        session = create_session(choice.source_ip, retries=max_retries)
    assert session is not None
    session.trust_env = False
    try:
        query = validate_query(creds.query_string, local_ip=choice.source_ip) if creds.query_string else ""
    except QueryError:
        query = ""
    if not query:
        try:
            query = detect_query_string(
                session,
                portal_host=portal_host,
                scheme=scheme,
                local_ip=choice.source_ip,
                timeout=timeout,
            )
        except QueryError as exc:
            detail = str(exc)
            extra = "\n".join(choice.lines)
            return _failure(f"{detail}\n{extra}", code="query_missing")
        creds.query_string = query

    if creds.password_encrypt:
        try:
            info = _post_form(
                session,
                f"{_origin(scheme, portal_host)}/eportal/InterFace.do?method=pageInfo",
                {"queryString": query},
                timeout,
            )
            payload = {}
            if info.status_code == 200:
                try:
                    parsed = info.json()
                except ValueError:
                    parsed = {}
                if isinstance(parsed, dict):
                    payload = parsed
            encrypted = rsa_encrypt_password(
                creds.password,
                str(payload.get("publicKeyModulus", "")),
                str(payload.get("publicKeyExponent", "") or "10001"),
            )
        except (RsaError, requests.RequestException, ValueError) as exc:
            return _failure(f"无法加密密码：{exc}", code="key")
    else:
        encrypted = creds.password

    if not referer:
        referer = f"{_origin(scheme, portal_host)}/eportal/index.jsp?{query}"
    session.headers["Origin"] = _origin(scheme, portal_host)
    session.headers["Referer"] = referer
    try:
        response = _post_form(
            session,
            f"{_origin(scheme, portal_host)}/eportal/InterFace.do?method=login",
            {
                "userId": creds.user_id,
                "password": encrypted,
                "service": creds.service,
                "queryString": query,
                "operatorPwd": creds.operator_pwd,
                "operatorUserId": creds.operator_user_id,
                "validcode": creds.validcode,
                "passwordEncrypt": "true" if creds.password_encrypt else "false",
            },
            timeout,
        )
    except requests.RequestException as exc:
        return _failure(f"连接门户失败：{exc}\n" + "\n".join(choice.lines), code="network")

    body = decode_body(response.content)
    verdict = classify_login(response.status_code, body)
    logger.info("门户结果 result=%s message=%s", verdict.result, verdict.message)
    if verdict.rejected:
        text = verdict.message or "门户拒绝了这次登录"
        return _failure(text, code="rejected", rejected=True, status=response.status_code)
    if not verdict.portal_accepted:
        text = verdict.message or "门户没有返回成功"
        return _failure(text, code="portal", status=response.status_code)

    if probe is None:
        report = assess_connectivity(timeout=min(timeout, 5), source_ip=choice.source_ip)
        online = report.online
        probe_detail = report.detail
    else:
        online = bool(probe(source_ip=choice.source_ip))
        probe_detail = "" if online else "外网探测没有收到 204"
    if not online:
        return _failure(
            "门户返回了 success，但外网探测没有确认。"
            + (probe_detail or "没有收到 204")
            + "。这次没有当成登录成功。",
            code="unconfirmed",
            status=response.status_code,
        )
    summary = public_summary(verdict)
    return LoginResult(
        success=True,
        status_code=response.status_code,
        body=summary,
        user_index=verdict.user_index,
        code="success",
        message=verdict.message or verdict.result,
    )


def login_with_session_retry(
    creds: PortalCredentials,
    host: str = DEFAULT_HOST,
    max_session_attempts: int = 1,
    request_retries: int = 0,
    timeout: int = DEFAULT_TIMEOUT,
    session: requests.Session | None = None,
    path: PathChoice | None = None,
    probe: ProbeFunc | None = None,
) -> LoginResult:
    """网络失败才换会话重试。门户拒绝或密码错误立刻停止。"""
    result = LoginResult(success=False, error="未执行", code="network")
    for attempt in range(1, max(1, max_session_attempts) + 1):
        result = login(
            creds,
            host=host,
            session=session,
            max_retries=request_retries,
            timeout=timeout,
            path=path,
            probe=probe,
        )
        if result.success or result.rejected or result.code in {"route", "query_missing", "key", "portal", "unconfirmed"}:
            return result
        if attempt >= max_session_attempts:
            break
    return result


def logout(
    host: str = DEFAULT_HOST,
    user_index: str = "",
    scheme: str = "http",
    timeout: int = 5,
    session: requests.Session | None = None,
    path: PathChoice | None = None,
) -> LoginResult:
    chosen_scheme, portal_host, port = split_origin(host, scheme)
    choice = path if path is not None else collect_host_path(portal_host, port)
    if session is None:
        session = create_session(choice.source_ip)
    url = f"{_origin(chosen_scheme, portal_host)}/eportal/InterFace.do?method=logout"
    data = {"userIndex": user_index} if user_index else {}
    try:
        response = _post_form(session, url, data, timeout)
    except requests.RequestException as exc:
        return LoginResult(success=False, error=f"注销请求失败：{exc}", code="network")
    verdict = classify_logout(response.status_code, decode_body(response.content))
    logger.info("注销结果 result=%s message=%s", verdict.result, verdict.message)
    if verdict.portal_accepted:
        return LoginResult(
            success=True,
            status_code=response.status_code,
            body=public_summary(verdict),
            code="success",
            message=verdict.message or verdict.result,
        )
    text = verdict.message or "注销没有返回 success"
    return LoginResult(success=False, status_code=response.status_code, error=text, code="portal", message=text)


def parse_login_response(body: str) -> dict:
    from campusnet_guard.eportal.response import parse_body

    data = parse_body(body)
    data.pop("userIndex", None)
    return data
