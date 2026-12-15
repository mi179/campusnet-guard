"""
校园网 ePortal 自动登录模块。

实现基于 requests 会话的完整认证流程：
  - 自动获取 RSA 公钥（pageInfo API）
  - 客户端加密密码（反转 → RSA-1024，与浏览器 JS 一致）
  - Cookie 管理（自动跟踪 JSESSIONID）
  - 请求级 / 会话级重试 + 指数退避

由 `campusnet login --current` 或后台守护流程调用。
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from typing import Optional
from urllib.parse import parse_qs, quote, unquote

import requests
from urllib3.util.retry import Retry

from cyber_lobster import portal_trace
from cyber_lobster.constants import DEFAULT_HOST, DEFAULT_SERVICE
from cyber_lobster.portal_binding import (
    PortalBindRuntimeState,
    PortalDirectHTTPAdapter,
    extract_portal_hostname,
    format_portal_url_host,
)

logger = logging.getLogger("cyber-lobster.login")

# ── 可调常量 ──────────────────────────────────────────────

DEFAULT_TIMEOUT = 10                              # 单次请求超时（秒）
DEFAULT_MAX_RETRIES = 3                           # 请求级重试次数
DEFAULT_SESSION_RETRIES = 3                       # 会话级重试次数

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/148.0.0.0 Safari/537.36 Edg/148.0.0.0"
)

# 已加密的密码 hash 是 256 位 hex（1024-bit RSA 输出）
RE_ENCRYPTED_HASH = re.compile(r"^[0-9a-f]{256}$")


NO_QUERY_STRING = (
    "没拿到认证参数（queryString），本次没有向认证服务器提交任何账号信息。"
    "如果当前已经在线，请先下线再试；否则请检查是否连着校园网"
)


# ── 数据结构 ──────────────────────────────────────────────

@dataclass
class PortalCredentials:
    """ePortal 认证凭据。

    注意:
        password 可以填原始密码（明文），登录时会自动 RSA 加密；
        也可以填已加密的 256 位 hex hash（跳过加密步骤）。
    """

    user_id: str                                   # 学号
    password: str                                  # 明文密码 或 已加密 hash
    service: str = DEFAULT_SERVICE                 # 运营商
    query_string: str = ""                         # 原请求中的 queryString
    operator_pwd: str = ""
    operator_user_id: str = ""
    validcode: str = ""
    password_encrypt: bool = True


@dataclass
class LoginResult:
    """登录结果。"""
    success: bool
    status_code: Optional[int] = None
    body: str = ""
    error: str = ""
    rejected: bool = False                         # 服务器明确拒绝，不要重复提交凭据
    submitted: bool = False                        # 登录请求已经尝试发出，本次调用不再重发
    direct_rule_hint: str = ""                     # GUI 不必解析可能包含敏感信息的错误原文
    fake_ip_detected: bool = False


# ── RSA 公钥检查（移植自路由器版 rsa-encrypt.py 的 check_key） ──

RE_KEY_HEX = re.compile(r"[0-9a-fA-F]{1,1024}")
MIN_MODULUS_BITS = 512


class PublicKeyError(RuntimeError):
    """认证服务器给的公钥起不到保护密码的作用。"""


def validate_public_key(modulus_hex: str, exponent_hex: str = "10001") -> None:
    """拒绝畸形或退化的公钥，例如 e=1 时“密文”可以直接还原出密码。

    这只是纵深防御：攻击者换成自己的一对格式正常的密钥，仍然能通过检查并解出
    密码。认证走明文 HTTP 时，客户端无法确认公钥来自真正的认证服务器。
    """
    for value in (modulus_hex, exponent_hex):
        if not isinstance(value, str) or not RE_KEY_HEX.fullmatch(value):
            raise PublicKeyError("拒绝使用认证服务器公钥：格式无效或过长")

    n = int(modulus_hex, 16)
    e = int(exponent_hex, 16)

    if e < 3:
        reason = "指数过小"
    elif e % 2 == 0:
        reason = "指数是偶数"
    elif n.bit_length() < MIN_MODULUS_BITS:
        reason = f"模数不足 {MIN_MODULUS_BITS} 位"
    elif n % 2 == 0:
        reason = "模数是偶数"
    elif e >= n:
        reason = "指数不小于模数"
    else:
        return
    raise PublicKeyError(f"拒绝使用认证服务器公钥：{reason}")


# ── RSA 加密（与浏览器 JS 行为一致） ──

def fetch_public_key(
    host: str,
    query_string: str,
    session: Optional[requests.Session] = None,
    timeout: int = 10,
) -> dict:
    """调用 pageInfo 接口获取 RSA 公钥。

    返回:
        {"publicKeyExponent": "10001",
         "publicKeyModulus": "<256-hex-char>"}
    失败时返回空 dict。
    """
    url_host = format_portal_url_host(host)
    url = f"http://{url_host}/eportal/InterFace.do?method=pageInfo"
    data = {"queryString": query_string}

    own_session = False
    if session is None:
        session = create_session(retries=1, host=host)
        own_session = True

    try:
        resp = session.post(url, data=data, timeout=timeout, allow_redirects=False)
        if resp.status_code == 200 and resp.text:
            info = resp.json()
            exp = info.get("publicKeyExponent", "")
            mod = info.get("publicKeyModulus", "")
            if exp and mod:
                logger.info("✅ 获取 RSA 公钥成功")
                return {"publicKeyExponent": exp, "publicKeyModulus": mod}
    except Exception as exc:
        logger.warning("获取公钥失败: %s", exc)
    finally:
        if own_session:
            session.close()

    return {}


def rsa_encrypt_password(password: str, modulus_hex: str, exponent_hex: str = "10001") -> str:
    """模拟浏览器 JS 的 RSA 加密流程。

    步骤:
      1. 密码反转:  password -> password[::-1]
      2. 取 charCode 得到字节数组
      3. 补零至 chunkSize (2 * (位数 - 1))
      4. 按小端序组装为大整数
      5. m^e mod n
      6. 输出 hex 字符串

    参数:
        password:     原始密码（明文）
        modulus_hex:  公钥 modulus（hex）
        exponent_hex: 公钥 exponent（hex，通常 10001）

    返回:
        密文 hex 字符串（不含空格），约 256 字符。

    异常:
        PublicKeyError: 公钥未通过 validate_public_key，此时不做任何加密。
    """
    validate_public_key(modulus_hex, exponent_hex)

    # 1. 反转
    rev = password[::-1]  # 与 JS: password.split("").reverse().join("") 一致

    # 2. charCode → 字节数组（JS charCodeAt 对 ASCII 返回 [0,127]）
    raw_bytes = rev.encode("utf-8", errors="replace")

    # 3. 计算 chunkSize（与 JS RSAKeyPair 构造函数一致）
    #    JS: biFromHex → BigInt  digits[] 是 16-bit 小端序
    #    modulus 有 N 个 digit → biHighIndex = N-1
    #    chunkSize = 2 * biHighIndex
    mod_digits = (len(modulus_hex) + 3) // 4  # 每 4 hex chars = 1 digit
    bi_high_index = mod_digits - 1
    # 但 biHighIndex 返回的是最高非零 digit 索引，
    # 对于满 1024-bit key，就是 N-1。
    # 安全起见也检查一下实际最高非零值的位置
    for i in range(bi_high_index, -1, -1):
        start = max(0, len(modulus_hex) - (i + 1) * 4)
        chunk = modulus_hex[start: start + 4]
        if int(chunk, 16) != 0:
            bi_high_index = i
            break

    chunk_size = 2 * bi_high_index

    # 补零至 chunk_size 字节
    if len(raw_bytes) > chunk_size:
        logger.warning("密码过长（%d > %d），将被截断", len(raw_bytes), chunk_size)
        raw_bytes = raw_bytes[:chunk_size]
    padded = raw_bytes + b"\x00" * (chunk_size - len(raw_bytes))

    # 4. 小端序 → 大整数（匹配 JS digit 排列）
    m = int.from_bytes(padded, "little")

    # 5. RSA 加密
    e = int(exponent_hex, 16)
    n = int(modulus_hex, 16)
    c = pow(m, e, n)

    # 6. hex 输出（小写，无 0x 前缀）
    cipher_hex = format(c, "x")

    # 补充前导零到 256 字符（JS biToHex 的行为）
    expected_len = len(modulus_hex)
    if len(cipher_hex) < expected_len:
        cipher_hex = cipher_hex.zfill(expected_len)

    return cipher_hex


def ensure_encrypted_password(
    creds: PortalCredentials,
    host: str,
    query_string: str = "",
    session: Optional[requests.Session] = None,
) -> str:
    """确保 password 是已加密的 hash。

    - 如果 `creds.password` 已经是 256 位 hex → 直接返回
    - 否则 → 获取公钥 → RSA 加密 → 返回 hex
    """
    pwd = creds.password.strip()
    if RE_ENCRYPTED_HASH.match(pwd):
        logger.info("密码已是加密 hash，跳过 RSA")
        return pwd

    qs = query_string or creds.query_string or _call_detect_query_string(
        host=host,
        bind_state=_get_session_bind_state(session, host),
    )
    if not qs:
        raise RuntimeError(NO_QUERY_STRING)

    key = fetch_public_key(host, qs, session=session)
    if not key:
        raise RuntimeError("无法获取 RSA 公钥，登录失败")

    logger.info("🔐 RSA 加密密码中...")
    encrypted = rsa_encrypt_password(pwd, key["publicKeyModulus"], key["publicKeyExponent"])
    logger.debug("加密结果: %s...", encrypted[:32])
    return encrypted


# ── Session 工厂 ──

def create_session(retries: int = DEFAULT_MAX_RETRIES,
                   backoff: float = 0.5,
                   *,
                   host: str = "",
                   route_inspector=None,
                   setsockopt_fn=None) -> requests.Session:
    """创建带连接级重试与可选物理网卡绑定的 requests Session。"""
    session = requests.Session()
    # Do not inherit HTTP_PROXY/HTTPS_PROXY from the environment. Campus
    # authentication endpoints are normally only reachable on the local campus
    # network, so using an upstream proxy often breaks login.
    session.trust_env = False

    # 只重试连接没建立成功的情况；请求一旦发出，绝不在底层自动重发账号密码
    retry_strategy = Retry(
        total=None,
        connect=retries,
        read=0,
        status=0,
        other=0,
        redirect=False,
        backoff_factor=backoff,
        allowed_methods=["POST"],
    )
    adapter = PortalDirectHTTPAdapter(
        host=host,
        max_retries=retry_strategy,
        route_inspector=route_inspector,
        setsockopt_fn=setsockopt_fn,
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    session.headers.update({
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    })

    return session


def prepare_session(session: requests.Session,
                    host: str,
                    referer: str = "") -> None:
    """为本次请求补齐 Host 相关的动态 header。"""
    url_host = format_portal_url_host(host)
    session.headers["Origin"] = f"http://{url_host}"
    if referer:
        session.headers["Referer"] = referer


def inject_cookies(session: requests.Session,
                   host: str,
                   username: str = "") -> None:
    """注入 ePortal 前端 Cookie（不含中文值，避免 latin-1 编码崩溃）。

    注意: 明文密码绝不能放入 Cookie，密码仅通过 form body RSA 加密传输。
    """
    jar = {
        "EPORTAL_COOKIE_OPERATORPWD": "",
        "EPORTAL_COOKIE_DOMAIN": "true",
        "EPORTAL_COOKIE_SAVEPASSWORD": "false",
        "EPORTAL_COOKIE_NEWV": "true",
        "EPORTAL_AUTO_LAND": "",
        "EPORTAL_COOKIE_SERVER": "",
        "EPORTAL_COOKIE_SERVER_NAME": "",
        "EPORTAL_USER_GROUP": "",
    }
    if username:
        jar["EPORTAL_COOKIE_USERNAME"] = username

    hostname = extract_portal_hostname(host) or host
    if ":" in hostname and not hostname.startswith("["):
        cookie_domain = f"[{hostname}].local"
    elif hostname.startswith("[") and hostname.endswith("]"):
        cookie_domain = f"{hostname}.local"
    elif "." not in hostname:
        cookie_domain = f"{hostname}.local"
    else:
        cookie_domain = hostname
    for name, value in jar.items():
        session.cookies.set(name, value, domain=cookie_domain, path="/")


# ── 核心登录逻辑 ──

def build_form_data(creds: PortalCredentials,
                    encrypted_password: str) -> dict[str, str]:
    """构造 x-www-form-urlencoded 请求体。"""
    return {
        "userId": creds.user_id,
        "password": encrypted_password,
        "service": creds.service,
        "queryString": creds.query_string,
        "operatorPwd": creds.operator_pwd,
        "operatorUserId": creds.operator_user_id,
        "validcode": creds.validcode,
        "passwordEncrypt": "true" if creds.password_encrypt else "false",
    }


def _raw_login(session: requests.Session,
               host: str,
               creds: PortalCredentials,
               encrypted_password: str,
               timeout: int) -> LoginResult:
    """无重试的底层登录调用。"""
    url_host = format_portal_url_host(host)
    url = f"http://{url_host}/eportal/InterFace.do?method=login"
    data = build_form_data(creds, encrypted_password)

    try:
        resp = session.post(url, data=data, timeout=timeout, allow_redirects=False)
        # 不用 resp.text：门户可能返回 GBK，按字节自己解码
        body = _decode_response(resp.content)
        return _judge_login_body(body, resp.status_code,
                                 secrets=(creds.password, encrypted_password))

    except requests.exceptions.Timeout:
        msg = f"POST 超时（>{timeout}s）"
        logger.warning(msg)
        return LoginResult(success=False, error=msg)

    except requests.exceptions.ConnectionError as e:
        msg = f"连接失败: {e}"
        logger.warning(msg)
        return LoginResult(success=False, error=msg)

    except requests.exceptions.RequestException as e:
        msg = f"请求异常: {e}"
        logger.error(msg)
        return LoginResult(success=False, error=msg)


def _clean_server_text(text: str, secrets: tuple) -> str:
    """服务器文字进日志前：抹掉本次提交的密码和密文、去控制字符、限长。"""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return re.sub(r"[\x00-\x1f\x7f]", " ", text).strip()[:200]


def _judge_login_body(body: str, status_code: int = 200,
                      secrets: tuple = ()) -> LoginResult:
    """只有 HTTP 200 且 JSON 里 result == "success" 才算登录成功。

    失败时 error 一定非空，避免调用方退回去打印服务器原始正文。
    """
    data = parse_login_response(body)
    if not isinstance(data, dict) or not isinstance(data.get("result"), str):
        msg = ("认证服务器返回的内容无法识别（不是带 result 字段的 JSON）"
               if status_code == 200 else f"认证服务器返回 HTTP {status_code}")
        logger.warning(msg)
        return LoginResult(success=False, status_code=status_code, body=body, error=msg)

    if data["result"] == "success":
        if status_code == 200:
            logger.info("✅ 登录成功")
            return LoginResult(success=True, status_code=200, body=body)
        msg = f"认证服务器返回 HTTP {status_code}"
        logger.warning(msg)
        return LoginResult(success=False, status_code=status_code, body=body, error=msg)

    reason = _clean_server_text(str(data.get("message") or ""), secrets)
    result_text = _clean_server_text(str(data["result"]), secrets)[:40]
    msg = reason or f"服务器拒绝登录（result={result_text}，未给原因）"
    logger.warning("登录被拒绝: %s", msg)
    return LoginResult(success=False, status_code=status_code, body=body, error=msg,
                       rejected=True)


def _get_session_bind_state(
    session: Optional[requests.Session],
    host: str,
) -> Optional[PortalBindRuntimeState]:
    if session is None or not host:
        return None
    try:
        adapter = session.get_adapter(f"http://{format_portal_url_host(host)}")
    except Exception:
        return None
    if isinstance(adapter, PortalDirectHTTPAdapter):
        return adapter.state
    return None


def _attach_binding_fallback_hint(
    session: requests.Session,
    host: str,
    result: LoginResult,
) -> LoginResult:
    """当认证或探测阶段发生物理网卡绑定回退且请求失败时，在错误信息中附带原因与 DIRECT 规则提示。"""
    if result.success or result.rejected or not host:
        return result
    try:
        adapter = session.get_adapter(f"http://{format_portal_url_host(host)}")
    except Exception:
        return result
    if not isinstance(adapter, PortalDirectHTTPAdapter):
        return result
    summary = adapter.fallback_summary()
    hint = adapter.fallback_direct_rule_hint()
    result.direct_rule_hint = hint
    result.fake_ip_detected = any(
        inspection.fake_ip_detected for inspection in adapter.state.inspections_by_ip.values()
    )
    if summary and (not hint or hint not in result.error) and summary not in result.error:
        suffix = f"（{summary}）"
        result.error = f"{result.error}{suffix}" if result.error else suffix
    return result


def login(creds: PortalCredentials,
          host: str = DEFAULT_HOST,
          referer: str = "",
          session: Optional[requests.Session] = None,
          max_retries: int = DEFAULT_MAX_RETRIES,
          timeout: int = DEFAULT_TIMEOUT) -> LoginResult:
    """
    执行一次 ePortal 登录。

    自动处理：
      - RSA 公钥获取（若密码为明文）
      - 密码加密（反转 + RSA-1024）
      - Cookie 注入
      - 登录请求只发一次

    参数:
        creds:       认证凭据（password 可为明文或已加密 hash）
        host:        认证服务器地址
        referer:     Referer URL，空则自动构建
        session:     可复用的 Session（自动共享 Cookie）
        max_retries: 网络失败后的重试次数
        timeout:     单次请求超时秒数

    返回:
        LoginResult
    """
    own_session = False
    if session is None:
        session = create_session(max_retries, host=host)
        own_session = True

    try:
        if own_session:
            inject_cookies(session, host,
                           username=creds.user_id)
        # ── queryString：现场抓到的优先（保存的可能已过期），都没有就什么都不提交 ──
        detected = _call_detect_query_string(
            host=host,
            bind_state=_get_session_bind_state(session, host),
        )
        if detected:
            creds = replace(creds, query_string=detected)
            logger.info("✅ 使用现场检测到的 queryString")
        elif not creds.query_string:
            logger.warning(NO_QUERY_STRING)
            portal_trace.login_result("no_query")
            return _attach_binding_fallback_hint(
                session,
                host,
                LoginResult(success=False, error=NO_QUERY_STRING),
            )

        if not referer:
            referer = build_referer(host, creds)
        prepare_session(session, host, referer)

        # ── RSA 加密密码（若尚未加密）──
        try:
            encrypted_pwd = ensure_encrypted_password(creds, host, session=session)
        except RuntimeError as exc:
            portal_trace.login_result("preparation_failed")
            return _attach_binding_fallback_hint(
                session,
                host,
                LoginResult(success=False, error=str(exc)),
            )

        # 一次调用最多发一次登录请求：发出后结果不明也不重发。
        # 连接建不起来的重试由 Session 的传输层完成；下一次尝试交给调用方决定。
        result = _raw_login(session, host, creds, encrypted_pwd, timeout)
        result.submitted = True
        outcome = "success" if result.success else "rejected" if result.rejected else "error"
        portal_trace.login_result(outcome, result.status_code)
        return _attach_binding_fallback_hint(session, host, result)
    finally:
        if own_session:
            session.close()


def login_with_session_retry(
        creds: PortalCredentials,
        host: str = DEFAULT_HOST,
        max_session_attempts: int = DEFAULT_SESSION_RETRIES,
        request_retries: int = DEFAULT_MAX_RETRIES,
        timeout: int = DEFAULT_TIMEOUT,
) -> LoginResult:
    """
    外层重试 —— 只在登录请求还没发出时（如拿不到公钥）重建 Session 再试。
    """
    result = LoginResult(success=False, error="未执行")
    for attempt in range(1, max_session_attempts + 1):
        logger.info("🔄 会话级重试 %d/%d", attempt, max_session_attempts)

        session = create_session(request_retries, host=host)
        try:
            inject_cookies(session, host,
                           username=creds.user_id)

            result = login(creds, host=host, session=session,
                           max_retries=request_retries, timeout=timeout)
        finally:
            session.close()

        if result.success or result.rejected or result.submitted:
            return result

        if attempt < max_session_attempts:
            delay = 5 * attempt
            logger.info("⏳ 休息 %d 秒后重建 Session...", delay)
            time.sleep(delay)

    return result


# ── queryString 自动检测 ──

def _call_detect_query_string(
    host: str = "",
    bind_state: Optional[PortalBindRuntimeState] = None,
) -> str:
    try:
        return detect_query_string(host=host, bind_state=bind_state)
    except TypeError:
        try:
            return detect_query_string(host=host)
        except TypeError:
            return detect_query_string()


def detect_query_string(
    test_url: str = "http://www.baidu.com/",
    timeout: int = 5,
    *,
    host: str = "",
    bind_state: Optional[PortalBindRuntimeState] = None,
    adapter_kwargs: Optional[dict] = None,
) -> str:
    """访问一个外网地址，从重定向中捕获 queryString。

    未认证时，网络会 302 跳到:
        http://<portal>/eportal/index.jsp?wlanuserip=...&...
    从中提取 query 部分返回（不包含前导 ?）。

    返回:
        queryString 字符串（如 "wlanuserip=198.51.100.24&..."），
        未捕获到时返回空字符串。
    """
    session = requests.Session()
    try:
        session.trust_env = False
        if host:
            adapter = PortalDirectHTTPAdapter(
                host=host,
                max_retries=Retry(total=0, redirect=False),
                state=bind_state,
                **(adapter_kwargs or {}),
            )
            session.mount("http://", adapter)
            session.mount("https://", adapter)
        resp = session.get(test_url, timeout=timeout, allow_redirects=False)
    except (requests.RequestException, ValueError):  # ValueError: 畸形跳转地址
        return ""
    finally:
        session.close()

    # 只认带 wlanuserip 的跳转，普通网站跳转的参数不算认证参数
    location = resp.headers.get("Location", "")
    if resp.status_code not in (301, 302, 303, 307, 308) or "?" not in location:
        return ""

    qs = location.split("?", 1)[1]
    if not parse_qs(_plain_query(qs)).get("wlanuserip"):
        return ""

    logger.info("📡 自动捕获 queryString（%d 字符）", len(qs))
    return qs


def build_double_encoded_qs(raw_query_string: str) -> str:
    """将 queryString URL 编码一次（适配 ePortal 的 POST 格式）。

    浏览器行为: JS 取 location.search.substr(1) 得到原始参数，
    然后 JavaScript 的 encodeURIComponent 对其编码。
    这里用 requests 的 URL 编码行为模拟（通过 data=dict 自动编码）。
    """
    # 直接返回原始参数，requests 的 data= 会帮我们编码一次
    return raw_query_string


# ── 辅助函数 ──

def _plain_query(query_string: str) -> str:
    """配置里可能存的是整体编码过的参数（wlanuserip%3D...），还原成普通形式。"""
    return query_string if "=" in query_string else unquote(query_string)


def build_referer(host: str, creds: PortalCredentials) -> str:
    """用本次实际的 queryString 构造 Referer，不填任何示例值。"""
    url_host = format_portal_url_host(host)
    query = quote(_plain_query(creds.query_string), safe="=&%:/.-_~+,")
    return f"http://{url_host}/eportal/index.jsp" + (f"?{query}" if query else "")


def _decode_response(raw: bytes) -> str:
    """先按 UTF-8 解码，失败再按 GB18030（GBK 的超集）。

    顺序不能反：UTF-8 中文常常能被 GBK“成功”解成乱码，甚至吞掉引号导致 JSON 解析失败。
    """
    for charset in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(charset)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def parse_login_response(body: str) -> dict:
    """解析 ePortal 返回的 JSON 响应。"""
    if not body:
        return {}
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return {"raw": body[:500]}


# ── 注销 ──

def logout(host: str = DEFAULT_HOST, timeout: int = 5) -> LoginResult:
    """发送 ePortal 注销请求。

    只有 HTTP 200 且 JSON 里 result == "success" 才算注销成功。
    以前还会试另外两个别家认证系统的地址并把任意 200 当成功，回复格式无从核实，已移除。
    """
    url_host = format_portal_url_host(host)
    url = f"http://{url_host}/eportal/InterFace.do?method=logout"
    session = create_session(retries=1, host=host)
    try:
        try:
            resp = session.post(url, data={}, timeout=timeout, allow_redirects=False)
        except requests.RequestException as exc:
            return _attach_binding_fallback_hint(
                session,
                host,
                LoginResult(success=False, error=f"注销请求失败: {type(exc).__name__}"),
            )

        body = _decode_response(resp.content)
        data = parse_login_response(body)
        if not isinstance(data, dict) or "result" not in data:
            msg = (f"认证服务器返回 HTTP {resp.status_code}" if resp.status_code != 200
                   else "认证服务器返回的内容无法识别，不能确认已下线")
        elif resp.status_code == 200 and data["result"] == "success":
            return LoginResult(success=True, status_code=200, body=body)
        else:
            msg = (_clean_server_text(str(data.get("message") or ""), ())
                   or f"认证服务器没有确认下线（HTTP {resp.status_code}）")
        return _attach_binding_fallback_hint(
            session,
            host,
            LoginResult(success=False, status_code=resp.status_code, body=body, error=msg),
        )
    finally:
        session.close()


# ── 独立运行入口 ──
#   python -m cyber_lobster.network_login

if __name__ == "__main__":
    import getpass as _getpass

    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s %(message)s",
    )

    uid = input("学号: ").strip()
    pwd = _getpass.getpass("密码（输入时不显示）: ")
    svc = input("运营商 [DX]: ").strip() or "DX"

    creds = PortalCredentials(user_id=uid, password=pwd, service=svc)
    result = login_with_session_retry(creds)
    if result.success:
        print("🎉 登录成功！（可访问 http://www.baidu.com 确认）")
        resp_data = parse_login_response(result.body)
        if resp_data:
            print("服务器响应:", json.dumps(resp_data, ensure_ascii=False, indent=2)[:500])
    else:
        print(f"❌ 登录失败: {result.error}")
        print(f"HTTP {result.status_code}: {result.body[:300]}")
