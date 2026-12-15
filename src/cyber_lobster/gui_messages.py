"""Short GUI messages. Keep raw adapter dumps and portal replies out of the log."""

from __future__ import annotations

from cyber_lobster.network_environment import NetworkEnvironmentReport
from cyber_lobster.network_login import LoginResult, NO_QUERY_STRING


def network_messages(online: bool, report: NetworkEnvironmentReport | None) -> tuple[str, ...]:
    if online:
        return ("网络已连通，当前可以正常上网。",)
    offline = "当前未联网，可能还没登录校园网。点“开始守护”可自动登录。"
    diagnosis = report.portal_binding if report else None
    if not diagnosis:
        return (offline,)
    route = diagnosis.inspection
    if route.fake_ip_detected:
        return (offline, "认证地址被代理改成了虚拟地址（Fake-IP），无法通过物理网卡直连。")
    if route.route_is_tun:
        tun = route.route_interface or "（名称未知）"
        if diagnosis.bind_ready and route.bind_interface:
            return (offline, f"认证流量默认会经过虚拟网卡 {tun}，登录时会尝试改走物理网卡 {route.bind_interface}。")
        return (offline, f"暂时无法指定物理网卡，登录时将使用系统默认的虚拟网卡 {tun}。")
    return (offline,)


def login_failure(result: LoginResult, *, watching: bool = False, action: str = "测试登录") -> str:
    # Map known categories only. Portal text can contain account or session data.
    if result.rejected:
        reason = next((key for key in ("用户名或密码错误", "密码错误", "余额不足", "在线终端数量超限",
                                      "设备未注册", "账号已停用", "账号已过期", "用户不存在")
                       if key in result.error), "")
        detail = f"（{reason}）" if reason else ""
        if watching:
            return f"认证服务器拒绝了本次登录{detail}，已自动停止守护，请检查账号状态后再手动开启。"
        return f"{action}失败，认证服务器拒绝了本次登录{detail}。请检查账号状态。"

    if result.error.startswith(NO_QUERY_STRING):
        reason = "没能获取登录参数，未提交账号"
    elif "公钥" in result.error:
        reason = "无法获取有效的认证公钥，未提交账号"
    elif "超时" in result.error:
        reason = "等待认证服务器回复超时"
    elif result.status_code and result.status_code != 200:
        reason = f"认证服务器返回 HTTP {result.status_code}"
    else:
        reason = "暂时无法确认认证结果"
    text = f"重连失败（{reason}），稍后会继续重试。" if watching else f"{action}失败（{reason}）。"
    rule = result.direct_rule_hint
    if rule:
        if result.fake_ip_detected:
            text += f"检测到代理虚拟地址（Fake-IP），请在代理软件里设置直连（{rule}），或者先暂停代理再试。"
        else:
            text += f"如果开着代理或 VPN，可以把认证地址设为直连（{rule}），或者先暂停代理再试。"
    return text
