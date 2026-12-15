#!/usr/bin/env python3
"""CampusNet Guard 实机测试监控（只读，仅标准库，macOS / Windows）。

先启动它，再去操作 CampusNet Guard；测完回来按 Ctrl+C，会生成 summary.txt。

它只做这些事：
  - 每秒读系统状态：到认证服务器的路由出口、默认路由、网卡地址、TUN、代理进程、系统代理
  - 每秒记每块网卡的收发字节增量，采样到认证服务器 / 探测站点的 TCP 连接
  - --launch-source 由本地 GUI 记录实际门户请求的套接字、回退状态和登录判定
  - 每 3 秒做一次探测：DNS（是不是 Fake-IP）、认证服务器能不能连（不绑定 / 绑物理网卡）、
    外网探测是被拦到认证页还是已通
  - 可选 --launch-app：由它启动 App，顺手把 App 的输出记下来

它不会：发送账号密码、修改路由 / DNS / 代理 / 防火墙、写任何系统设置、联网上传任何东西。
输出目录默认 ~/campusnet-livetest/<时间>/，里面的内容不要提交进 git。
学号、userIndex、queryString 等会在落盘前打码。
"""

from __future__ import annotations

import argparse
import getpass
import ipaddress
import json
import os
import re
import signal
import struct
import zipfile
from urllib.parse import urljoin, urlsplit
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

IP_BOUND_IF = 25  # macOS <netinet/in.h>
IPV6_BOUND_IF = 125

TUN_PROCESS_NAMES = ("v2rayN", "sing-box", "xray", "mihomo", "clash", "Clash", "Shadowrocket",
                     "Surge", "Stash", "Verge", "hysteria", "tun2socks")
APP_PROCESS_NAMES = ("CampusNet Guard", "campusnet", "campusnet-guard", "cyber-lobster")

# ───────────────────────── 纯函数：解析与打码（单测覆盖）─────────────────────────


def parse_route_get(text: str) -> dict:
    """解析 `route -n get <目标>` 的输出，只取 interface / gateway / destination。"""
    out: dict = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key in ("interface", "gateway", "destination"):
            out[key] = value.strip()
    return out


def parse_ifconfig(text: str) -> dict:
    """解析 `ifconfig -a`：{网卡: {"up": bool, "inet": [ip...], "status": str}}。"""
    ifaces: dict = {}
    current = None
    for raw in text.splitlines():
        if raw and not raw[0].isspace():
            name, _, rest = raw.partition(":")
            current = name.strip()
            flags = re.search(r"<([^>]*)>", rest)
            ifaces[current] = {
                "up": bool(flags and "UP" in flags.group(1).split(",")),
                "inet": [], "inet6": [],
                "status": "",
            }
            continue
        if current is None:
            continue
        line = raw.strip()
        if line.startswith("inet "):
            ifaces[current]["inet"].append(line.split()[1])
        elif line.startswith("inet6 "):
            ifaces[current]["inet6"].append(line.split()[1].split("%")[0])
        elif line.startswith("status:"):
            ifaces[current]["status"] = line.split(":", 1)[1].strip()
    return ifaces


def parse_netstat_ib(text: str) -> dict:
    """解析 `netstat -ib`：{网卡: (收字节, 发字节)}，每块网卡只取 <Link#> 那一行。"""
    counters: dict = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 10 or not fields[2].startswith("<Link#"):
            continue
        name = fields[0].rstrip("*")
        if name in counters:
            continue
        try:
            nums = fields[-7:]
            counters[name] = (int(nums[2]), int(nums[5]))  # Ibytes, Obytes
        except ValueError:
            continue
    return counters


def _split_addr(token: str) -> tuple[str, int] | None:
    host, dot, port = token.rpartition(".")
    if not dot or not port.isdigit():
        return None
    return host, int(port)


def parse_netstat_tcp(text: str) -> list[tuple[str, int, str, int, str]]:
    """解析 `netstat -anp tcp`：[(本机IP, 本机端口, 对端IP, 对端端口, 状态)]。"""
    conns = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 6 or not fields[0].startswith("tcp"):
            continue
        local = _split_addr(fields[3])
        remote = _split_addr(fields[4])
        if not local or not remote:
            continue
        conns.append((local[0], local[1], remote[0], remote[1], fields[5]))
    return conns


def is_fake_ip(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network("198.18.0.0/15")
    except ValueError:
        return False


def iface_for_ip(ifaces: dict, ip: str) -> str:
    """本机源地址 → 网卡名；找不到返回 '?'。"""
    for name, info in ifaces.items():
        if ip in info.get("inet", []):
            return name
    return "?"


def is_tun_name(name: str) -> bool:
    return name.startswith(("utun", "tun", "tap", "ppp", "ipsec"))


_SECRET_KEYS = r"userIndex|queryString|password|passwd|pwd|token|JSESSIONID|EPORTAL_[A-Z_]+|userId|userid|username"


def mask_text(text: str, secrets: tuple[str, ...] = ()) -> str:
    """落盘前打码：学号、userIndex/queryString 等的值、长十六进制串。"""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    text = re.sub(rf'("?(?:{_SECRET_KEYS})"?\s*[=:]\s*"?)([^&\s"\',;}}]+)', r"\1***", text, flags=re.I)
    text = re.sub(r"\b[0-9a-fA-F]{24,}\b", "***", text)
    return text


def mask_obj(obj, secrets: tuple[str, ...] = ()):
    if isinstance(obj, str):
        return mask_text(obj, secrets)
    if isinstance(obj, dict):
        return {k: mask_obj(v, secrets) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mask_obj(v, secrets) for v in obj]
    return obj


def redact_location(location: str) -> str:
    """Location 头只保留主机、路径和参数名，不留参数值（里面有 wlanuserip 等）。"""
    base, _, query = location.partition("?")
    if not query:
        return base
    keys = ",".join(p.split("=", 1)[0] for p in query.split("&") if p)
    return f"{base}?[{keys}]"


def classify_probe(status: int | None, location: str, portal_host: str) -> str:
    if status is None:
        return "error"
    if 300 <= status < 400:
        if portal_host in location or "wlanuserip" in location:
            return "redirect_to_portal"  # 未认证，被拦到认证页
        return "redirect_other"
    if 200 <= status < 300:
        return "reachable"
    return f"http_{status}"


# ───────────────────────── 总结（纯函数，吃事件列表）─────────────────────────


def read_app_events(directory: Path) -> list[dict]:
    path = directory / "app-events.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # concurrent write or interrupted final line
    return rows


def app_summary(events: list[dict], app_events: list[dict]) -> list[str]:
    lines = ["== App 认证记录（不含监控探测）=="]
    operations = {"key": "取公钥", "login": "登录", "logout": "注销"}
    modes = {"bound": "使用绑定模式，未回退", "default": "系统默认路由",
             "disabled": "沿用此前回退", "bind_failed": "绑定失败后回退",
             "connect_failed": "绑定建连失败后回退", "fake_ip": "Fake-IP 回退",
             "unavailable": "绑定不可用，已回退"}
    outcomes = {"success": "门户确认成功", "rejected": "门户拒绝", "error": "未确认成功",
                "no_query": "缺少认证参数，未提交", "preparation_failed": "登录准备失败，未提交"}
    snapshots = [e for e in events if e["kind"] == "ifaces"]
    saw_login = False
    for e in app_events:
        if e["kind"] == "app_ready":
            lines.append(f"{e['t']}  App 认证监控已启用")
        elif e["kind"] == "app_request":
            saw_login |= e["op"] == "login"
            snapshot = next((s["value"] for s in reversed(snapshots) if s["t"] <= e["t"]), {})
            matches = [name for name, info in snapshot.items()
                       if e["source"] in info["inet"] or e["source"] in info.get("inet6", [])]
            source = matches[0] if len(matches) == 1 else "未知"
            bound = {"-": "未绑定", "?": "未知"}.get(e["bound"], e["bound"])
            if bound.startswith("#") and bound[1:].isdecimal():
                # Windows v4 can report the IPv4 index with reversed bytes.
                # Only resolve a unique index in the snapshot at request time.
                index = int(bound[1:])
                candidates = {index}
                if e["source"] and ":" not in e["source"] and 0 < index < 2**32:
                    candidates.add(int.from_bytes(index.to_bytes(4, "big"), "little"))
                names = [name for name, info in snapshot.items() if info.get("index") in candidates]
                bound = names[0] if len(names) == 1 else "未知"
            lines.append(f"{e['t']}  {operations[e['op']]}请求  源网卡={source}  "
                         f"内核绑定={bound}  {modes.get(e['mode'], '绑定状态未知')}")
        elif e["kind"] == "app_result":
            status = f" HTTP {e['status']}" if e.get("status") else ""
            lines.append(f"{e['t']}  登录结果  {outcomes[e['outcome']]}{status}")
    if not saw_login:
        lines.append("没有记录到 App 登录请求，不能根据外网状态或监控探测判断登录出口。")
    return lines + [""]


def build_summary(events: list[dict], counters: list[dict], portal_host: str,
                  app_events: list[dict] | None = None) -> str:
    lines: list[str] = []
    if not events and not app_events:
        return "没有记录到任何事件。\n"
    timeline = events or app_events
    t0, t1 = timeline[0]["t"], timeline[-1]["t"]
    lines.append(f"监控时间: {t0} → {t1}")
    lines.append(f"认证服务器: {portal_host}")
    lines.append("")
    lines.extend(app_summary(events, app_events or []))

    lines.append("== 状态变化时间线 ==")
    for ev in events:
        if ev["kind"] == "state":
            lines.append(f"{ev['t']}  {ev['what']}: {ev['value']}")
        elif ev["kind"] == "probe_flip":
            lines.append(f"{ev['t']}  外网探测: {ev['from']} → {ev['to']}")
    lines.append("")

    ifaces_seen: dict = {}
    tun_names: set[str] = set()
    for ev in events:
        if ev["kind"] == "ifaces":
            ifaces_seen.update(ev["value"])
            tun_names.update(n for n, info in ev["value"].items() if info.get("tun"))
    own_ports: set[int] = set()
    for ev in events:
        if ev["kind"] == "probe":
            own_ports.update(ev.get("ports", []))

    by_iface: dict[str, int] = {}
    seen_conn: set = set()
    detail: list[str] = []
    for ev in events:
        if ev["kind"] != "conn":
            continue
        if ev["local_port"] in own_ports:
            continue  # 监控自己的探测连接，不算 App 的
        key = (ev["local_ip"], ev["local_port"], ev["remote"])
        if key in seen_conn:
            continue
        seen_conn.add(key)
        iface = ev.get("iface") or iface_for_ip(ifaces_seen, ev["local_ip"])
        by_iface[iface] = by_iface.get(iface, 0) + 1
        detail.append(f"{ev['t']}  {ev['local_ip']}:{ev['local_port']} → {ev['remote']}  网卡={iface}")
    lines.append("== 系统 TCP 采样（排除已知探测端口，不能归属到具体 App）==")
    if by_iface:
        for iface, n in sorted(by_iface.items(), key=lambda kv: -kv[1]):
            tag = "TUN" if iface in tun_names else "物理/其它"
            lines.append(f"  {iface}（{tag}）: {n} 条")
        lines.extend("  " + d for d in detail[:60])
    else:
        lines.append("  （未采到其它连接，短连接可能落在两次采样之间）")
    lines.append("")

    totals: dict[str, list[int]] = {}
    for row in counters:
        for name, (din, dout) in row["d"].items():
            acc = totals.setdefault(name, [0, 0])
            acc[0] += din
            acc[1] += dout
    lines.append("== 监控期间各网卡累计字节（收/发）==")
    for name, (din, dout) in sorted(totals.items(), key=lambda kv: -(kv[1][0] + kv[1][1])):
        if din or dout:
            lines.append(f"  {name}: 收 {din:,}  发 {dout:,}")
    lines.append("")

    probes = [ev for ev in events if ev["kind"] == "probe"]
    lines.append("== 探测摘要 ==")
    fake = [p for p in probes if p.get("dns_fake")]
    lines.append(f"  外网探测域名被解析成 Fake-IP(198.18.0.0/15): {len(fake)}/{len(probes)} 次")
    for label, field in (("认证服务器 TCP（不绑定）", "portal_plain"), ("认证服务器 TCP（绑物理网卡）", "portal_bound")):
        attempted = [p[field] for p in probes if p.get(field) is not None]
        oks = sum(1 for result in attempted if result.get("ok"))
        lines.append(f"  {label}: 成功 {oks}/{len(attempted)} 次，未执行 {len(probes)-len(attempted)} 次")
    cls: dict[str, int] = {}
    for p in probes:
        cls[p.get("http_class", "?")] = cls.get(p.get("http_class", "?"), 0) + 1
    lines.append("  外网探测结果分布: " + ", ".join(f"{k}×{v}" for k, v in sorted(cls.items())))
    lines.append("")
    lines.append("学号、userIndex、queryString 等已打码；本目录不要提交进 git。")
    return "\n".join(lines) + "\n"


# ───────────────────────── 采集（调用系统命令，可注入）─────────────────────────


def run_cmd(argv: list[str], timeout: float = 5.0) -> str:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, errors="replace")
        return proc.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def raw_get(ip: str, port: int, host_header: str, path: str = "/",
            bound_if: str | int | None = None, timeout: float = 3.0) -> dict:
    """自己拼一个只读 GET：可选把 socket 绑到某块网卡。不带任何凭据。"""
    started = time.monotonic()
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    result: dict = {"ok": False}
    try:
        if bound_if:
            if isinstance(bound_if, int):  # Windows IPv4 interface index
                sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", bound_if))
            else:
                idx = socket.if_nametoindex(bound_if)
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, IPV6_BOUND_IF, idx)
                else:
                    sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, idx)
        sock.connect((ip, port))
        local_ip, local_port = sock.getsockname()[:2]
        result.update(ok=True, local_ip=local_ip, local_port=local_port,
                      ms=int((time.monotonic() - started) * 1000))
        request = f"GET {path} HTTP/1.1\r\nHost: {host_header}\r\nConnection: close\r\nUser-Agent: campusnet-livetest\r\n\r\n"
        sock.sendall(request.encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 8192:
            chunk = sock.recv(2048)
            if not chunk:
                break
            data += chunk
        head = data.split(b"\r\n\r\n", 1)[0].decode("latin-1", errors="replace")
        if path == "/eportal/":
            result["marker"] = any(m in data.lower() for m in (b"eportal", b"wlanuserip", b"ruijie"))
        first = head.split("\r\n", 1)[0].split()
        if len(first) >= 2 and first[1].isdigit():
            result["status"] = int(first[1])
        for line in head.split("\r\n")[1:]:
            if line.lower().startswith("location:"):
                result["location"] = line.split(":", 1)[1].strip()
    except OSError as exc:
        result.setdefault("err", f"{type(exc).__name__}: {exc}")
    finally:
        sock.close()
    return result


# Read only selected fields. The target is passed as data, never PowerShell source.
_WIN_SNAPSHOT = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$active = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | Select-Object -ExpandProperty ifIndex)
$routes = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object { $_.RouteMetric + $_.InterfaceMetric })
$ips = @(Get-NetIPAddress | Where-Object AddressState -eq 'Preferred')
$stats = @(Get-NetAdapterStatistics)
$best = Find-NetRoute -RemoteIPAddress $env:CAMPUSNET_MONITOR_IP |
    Where-Object { $_.PSObject.Properties.Name -contains 'NextHop' } | Select-Object -First 1
$items = @(foreach ($a in (Get-NetAdapter -IncludeHidden | Where-Object Status -eq 'Up')) {
    $ix = $a.ifIndex
    $st = $stats | Where-Object Name -eq $a.Name | Select-Object -First 1
    $gw = $routes | Where-Object InterfaceIndex -eq $ix | Select-Object -First 1
    [pscustomobject]@{
        name = $a.Name; index = [int]$ix; physical = ($active -contains $ix -and $a.Virtual -eq $false)
        tun = (($a.Name + ' ' + $a.InterfaceDescription) -match 'wintun|tun|wireguard|v2ray|clash|sing-box|tap-windows')
        inet = @($ips | Where-Object { $_.InterfaceIndex -eq $ix -and $_.AddressFamily -eq 'IPv4' } | Select-Object -ExpandProperty IPAddress)
        inet6 = @($ips | Where-Object { $_.InterfaceIndex -eq $ix -and $_.AddressFamily -eq 'IPv6' } | Select-Object -ExpandProperty IPAddress)
        gateway = [string]$gw.NextHop; rx = [long]$st.ReceivedBytes; tx = [long]$st.SentBytes
    }
})
$px = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
[pscustomobject]@{
    items = $items; route = [string]$best.InterfaceAlias; default = [string]$routes[0].InterfaceAlias
    proxy = [bool]($px.ProxyEnable -or $px.AutoConfigURL)
    processes = @(Get-Process | Where-Object ProcessName -Match '^(v2rayN|xray|sing-box|clash|mihomo)$' | Select-Object -ExpandProperty ProcessName -Unique)
} | ConvertTo-Json -Depth 5 -Compress
"""


def windows_snapshot(host: str) -> dict:
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WIN_SNAPSHOT],
        env={**os.environ, "CAMPUSNET_MONITOR_IP": host}, capture_output=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
    return json.loads(proc.stdout.decode("utf-8-sig"))


def gateway_interfaces(host: str) -> list[tuple[str, str | int]]:
    if sys.platform == "win32":
        return [(a["name"], a["index"]) for a in windows_snapshot(host)["items"]
                if a["physical"] and not a["tun"] and a["inet"] and a["gateway"] not in ("", "0.0.0.0")]
    default = parse_route_get(run_cmd(["route", "-n", "get", "default"]))
    candidates = []
    for name, info in parse_ifconfig(run_cmd(["ifconfig", "-a"])).items():
        if not (re.fullmatch(r"en\d+", name) and info["up"] and info["inet"]
                and info["status"] != "inactive"):
            continue
        gw = default.get("gateway") if name == default.get("interface") else None
        if not gw:
            gw = run_cmd(["ipconfig", "getoption", name, "router"]).strip()
        if gw and gw != "0.0.0.0":
            candidates.append((name, name))
    return candidates


def portal_redirect(response: dict, host: str) -> bool:
    if not 300 <= response.get("status", 0) < 400:
        return False
    try:
        target = urlsplit(response.get("location", ""))
        return (target.scheme in ("http", "https") and target.hostname == host
                and target.path.lower().startswith("/eportal/"))
    except ValueError:
        return False


def detect_gateway(host: str, port: int, domain: str, *, progress=None) -> tuple[str, str] | None:
    """Check for a physical gateway plus a portal response. Never follow redirects."""
    candidates = gateway_interfaces(host)
    if not candidates and progress:
        progress("还没找到有网关的物理网卡，请检查 Wi-Fi 或网线。")
    for name, device in candidates:
        reply = raw_get(host, port, host, "/eportal/", bound_if=device, timeout=2)
        if 200 <= reply.get("status", 0) < 300 and reply.get("marker"):
            return name, "认证服务响应"
        if reply.get("location"):
            reply["location"] = urljoin(f"http://{host}/eportal/", reply["location"])
            if portal_redirect(reply, host):
                return name, "认证服务跳转"
        if progress:
            status = reply.get("status")
            detail = f"HTTP {status}" if status else "未收到 HTTP 响应"
            progress(f"{name} 已有网关，尚未识别到校园网认证页（{detail}）。")
        try:
            ip = socket.gethostbyname(domain)
        except OSError:
            continue
        if not is_fake_ip(ip) and portal_redirect(raw_get(ip, 80, domain, bound_if=device, timeout=2), host):
            return name, "校园网认证跳转"
    return None


def wait_for_gateway(mon: Monitor) -> str | None:
    print("正在等待校园网。确认已接入后可按回车直接启动，按 Ctrl+C 保存记录并退出。", flush=True)
    last_notice = None

    def progress(reason: str) -> None:
        nonlocal last_notice
        now = time.monotonic()
        if last_notice is None or now - last_notice >= 15:
            print(f"[{mon._now()}] {reason}", flush=True)
            last_notice = now
        mon.emit("gateway_wait", reason=reason)
        mon.state("等待校园网", reason, show=False)
        mon.write_summary([])

    while not mon.stop.is_set():
        try:
            match = detect_gateway(mon.host, mon.port, mon.probe_domain, progress=progress)
            if match:
                return f"{match[0]}（{match[1]}）"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            progress(f"网关检测暂不可用（{type(exc).__name__}），稍后重试。")
        if mon.stop.is_set():
            break
        if sys.platform == "win32":
            import msvcrt
            for _ in range(30):
                if msvcrt.kbhit() and msvcrt.getwch() == "\r":
                    return "手动启动"
                if mon.stop.wait(0.1):
                    break
        elif sys.stdin.isatty():
            import select
            if select.select([sys.stdin], [], [], 3)[0] and sys.stdin.readline():
                return "手动启动"
        else:
            mon.stop.wait(3)
    return None


# ───────────────────────── 监控主体 ─────────────────────────


class Monitor:
    def __init__(self, out_dir: Path, host: str, port: int, probe_domain: str,
                 interval: float, secrets: tuple[str, ...]):
        self.out_dir = out_dir
        self.host = host
        self.port = port
        self.probe_domain = probe_domain
        self.interval = interval
        self.secrets = secrets
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.source_app: subprocess.Popen | None = None
        self.events: list[dict] = []
        self.counters: list[dict] = []
        self.own_ports: set[int] = set()
        self._last_state: dict[str, str] = {}
        self._last_counters: dict[str, tuple[int, int]] = {}
        self._seen_conns: set = set()
        self._last_class: str | None = None
        self._ifaces: dict = {}
        self._watch_ips: set[str] = set()
        self.events_f = open(out_dir / "events.jsonl", "a", encoding="utf-8", buffering=1)
        self.counters_f = open(out_dir / "counters.jsonl", "a", encoding="utf-8", buffering=1)

    # ---- 输出 ----
    def _now(self) -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]

    def emit(self, kind: str, **fields) -> dict:
        ev = {"t": self._now(), "kind": kind, **fields}
        ev = mask_obj(ev, self.secrets)
        with self.lock:
            if self.events_f.closed:  # an in-flight probe completed after shutdown
                return ev
            self.events.append(ev)
            self.events_f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return ev

    def state(self, what: str, value: str, show: bool = True) -> None:
        if self._last_state.get(what) == value:
            return
        first = what not in self._last_state
        self._last_state[what] = value
        self.emit("state", what=what, value=value)
        if show:
            print(f"[{self._now()}] {what}: {value}" + ("  (初始)" if first else ""), flush=True)

    # ---- 采样 ----
    def record_counters(self, cur: dict) -> None:
        delta = {}
        for name, (rx, tx) in cur.items():
            prev = self._last_counters.get(name)
            if prev and (rx - prev[0] > 0 or tx - prev[1] > 0):
                delta[name] = (rx - prev[0], tx - prev[1])
        self._last_counters = cur
        if delta:
            row = {"t": self._now(), "d": delta}
            self.counters.append(row)
            self.counters_f.write(json.dumps({"t": row["t"], "d": delta}) + "\n")

    def sample_windows(self) -> None:
        data = windows_snapshot(self.host)
        items = data["items"]
        self._ifaces = {a["name"]: a for a in items}
        self.emit_if_changed_ifaces(self._ifaces)
        self.state("到认证服务器的出口网卡", data["route"] or "?")
        self.state("默认路由网卡", data["default"] or "?")
        self.state("带地址的 TUN 网卡", ",".join(a["name"] for a in items if a["tun"] and a["inet"]) or "无")
        self.state("代理/TUN 进程", ",".join(data["processes"]) or "无")
        self.state("系统代理", "已开启" if data["proxy"] else "未开启")
        self.record_counters({a["name"]: (a["rx"], a["tx"]) for a in items})

    def sample_once(self) -> None:
        if sys.platform == "win32":
            self.sample_windows()
            return
        ifaces = parse_ifconfig(run_cmd(["ifconfig", "-a"]))
        self._ifaces = ifaces
        active = {n: i for n, i in ifaces.items() if (i["inet"] or i["inet6"]) and n != "lo0"}
        self.emit_if_changed_ifaces(active)

        portal = parse_route_get(run_cmd(["route", "-n", "get", self.host]))
        self.state("到认证服务器的出口网卡", portal.get("interface", "?"))
        self.state("到认证服务器的网关", portal.get("gateway", "-"), show=False)
        default = parse_route_get(run_cmd(["route", "-n", "get", "default"]))
        self.state("默认路由网卡", default.get("interface", "?"))

        tuns = sorted(n for n in active if is_tun_name(n) and active[n]["inet"])
        self.state("带地址的 TUN 网卡", ",".join(tuns) or "无")

        procs = run_cmd(["ps", "-axo", "comm"])
        names = sorted({Path(p.strip()).name for p in procs.splitlines()[1:]})
        tun_procs = sorted(n for n in names if any(k.lower() in n.lower() for k in TUN_PROCESS_NAMES))
        app_procs = sorted(n for n in names if n in APP_PROCESS_NAMES)
        self.state("代理/TUN 进程", ",".join(tun_procs) or "无")
        if self.source_app is not None and self.source_app.poll() is None:
            app_procs.append("本机源码版")
        self.state("CampusNet 进程", ",".join(app_procs) or "未运行")

        self.record_counters(parse_netstat_ib(run_cmd(["netstat", "-ib"])))

        # 到认证服务器 / 探测站点的连接
        watch = {self.host} | self._watch_ips
        for local_ip, local_port, remote_ip, remote_port, st in parse_netstat_tcp(
                run_cmd(["netstat", "-anp", "tcp"])):
            if remote_ip not in watch:
                continue
            key = (local_ip, local_port, remote_ip, remote_port)
            if key in self._seen_conns:
                continue
            self._seen_conns.add(key)
            iface = iface_for_ip(ifaces, local_ip)
            self.emit("conn", local_ip=local_ip, local_port=local_port,
                      remote=f"{remote_ip}:{remote_port}", state=st, iface=iface)
            print(f"[{self._now()}] 连接 {remote_ip}:{remote_port} 源={local_ip} 网卡={iface}"
                  f"{'（监控自己的探测）' if local_port in self.own_ports else ''}", flush=True)

    def emit_if_changed_ifaces(self, active: dict) -> None:
        summary = {n: {"inet": i["inet"], "inet6": i["inet6"], "tun": i.get("tun", is_tun_name(n)),
                       "index": i.get("index")}
                   for n, i in sorted(active.items())}
        text = json.dumps(summary, sort_keys=True)
        if self._last_state.get("__ifaces") == text:
            return
        self._last_state["__ifaces"] = text
        self.emit("ifaces", value=summary)
        shown = "  ".join(f"{n}={','.join(v['inet'])}{'(TUN)' if v['tun'] else ''}"
                          for n, v in summary.items() if v["inet"]) or "无"
        print(f"[{self._now()}] 带 IPv4 的网卡: {shown}", flush=True)

    def sample_slow_once(self) -> None:
        self.state("系统代理", self._system_proxy())
        primary = self._primary_iface()
        self.state("系统首选网卡(scutil)", primary)

    @staticmethod
    def _system_proxy() -> str:
        text = run_cmd(["scutil", "--proxy"])
        on = [k for k in ("HTTPEnable", "HTTPSEnable", "SOCKSEnable", "ProxyAutoConfigEnable")
              if re.search(rf"{k}\s*:\s*1", text)]
        return ",".join(on) or "未开启"

    @staticmethod
    def _primary_iface() -> str:
        text = run_cmd(["scutil", "--nwi"])
        m = re.search(r"IPv4 network interface information\s*\n\s*(\S+)\s*:", text)
        return m.group(1) if m else "无"

    # ---- 探测（独立线程，每 3 秒）----
    def probe_once(self) -> None:
        ifaces = self._ifaces
        if sys.platform == "win32":
            phys = [n for n, i in ifaces.items() if i["inet"] and i["physical"] and not i["tun"] and i["gateway"]]
        else:
            phys = [n for n, i in ifaces.items()
                    if i["inet"] and n.startswith("en") and "inactive" not in i["status"]]
        record: dict = {"domain": self.probe_domain}
        try:
            infos = socket.getaddrinfo(self.probe_domain, 80, socket.AF_INET, socket.SOCK_STREAM)
            ip = infos[0][4][0]
        except OSError as exc:
            record.update(dns_err=f"{type(exc).__name__}", http_class="error")
            self.emit("probe", **record)
            return
        record.update(dns_ip=ip, dns_fake=is_fake_ip(ip))
        self._watch_ips.add(ip)

        ports: list[int] = []

        def remember(res: dict) -> dict:
            if res.get("local_port"):
                self.own_ports.add(res["local_port"])
                ports.append(res["local_port"])
            return {k: res[k] for k in ("ok", "ms", "err", "local_ip") if k in res}

        record["portal_plain"] = remember(raw_get(self.host, self.port, self.host, "/eportal/"))
        if phys:
            record["bound_iface"] = phys[0]
            device = ifaces[phys[0]].get("index") or phys[0]
            record["portal_bound"] = remember(raw_get(self.host, self.port, self.host, "/eportal/", bound_if=device))

        res = raw_get(ip, 80, self.probe_domain, "/")
        remember(res)
        location = res.get("location", "")
        record["http_status"] = res.get("status")
        record["http_location"] = redact_location(location)
        record["http_class"] = classify_probe(res.get("status"), location, self.host)
        if "err" in res:
            record["http_err"] = res["err"]
        record["ports"] = ports
        self.emit("probe", **record)

        cls = record["http_class"]
        if self._last_class is not None and cls != self._last_class:
            self.emit("probe_flip", **{"from": self._last_class, "to": cls})
            print(f"[{self._now()}] 外网探测: {self._last_class} → {cls}", flush=True)
        elif self._last_class is None:
            print(f"[{self._now()}] 外网探测初始: {cls}（Fake-IP={'是' if record['dns_fake'] else '否'}）", flush=True)
        self._last_class = cls

    def probe_loop(self) -> None:
        while not self.stop.is_set():
            try:
                self.probe_once()
            except Exception as exc:  # 监控自己不能崩
                self.emit("monitor_error", where="probe", err=f"{type(exc).__name__}: {exc}")
            self.stop.wait(3.0)

    def run(self, app=None) -> None:
        threading.Thread(target=self.probe_loop, daemon=True).start()
        n = 0
        previous = []
        while not self.stop.is_set():
            if app is not None and app.poll() is not None:
                break
            try:
                self.sample_once()
                if n % 3 == 0 and sys.platform != "win32":
                    self.sample_slow_once()
                current = read_app_events(self.out_dir)
                if current != previous or n % 10 == 0:
                    self.write_summary(current)
                    if current != previous:
                        print("\n".join(app_summary(self.events, current)), flush=True)
                    previous = current
            except Exception as exc:
                self.emit("monitor_error", where="sample", err=f"{type(exc).__name__}: {exc}")
            n += 1
            self.stop.wait(self.interval)

    def write_summary(self, app_events: list[dict]) -> Path:
        with self.lock:
            events = list(self.events)
        text = build_summary(events, self.counters, self.host, app_events)
        path = self.out_dir / "summary.txt"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(mask_text(text, self.secrets), encoding="utf-8")
        tmp.replace(path)
        return path

    def finish(self) -> Path:
        self.stop.set()
        with self.lock:
            self.events_f.close()
        self.counters_f.close()
        return self.write_summary(read_app_events(self.out_dir))


def launch_app(path: str, out_dir: Path, secrets: tuple[str, ...], stop: threading.Event):
    log = open(out_dir / "app.log", "a", encoding="utf-8", buffering=1)
    proc = subprocess.Popen([path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace")

    def pump():
        assert proc.stdout is not None
        for line in proc.stdout:
            log.write(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} {mask_text(line.rstrip(), secrets)}\n")
        log.close()
        stop.set()  # App 关了，监控跟着收尾

    threading.Thread(target=pump, daemon=True).start()
    return proc


def package_results(directory: Path) -> Path:
    target = directory.parent / f"CampusNet-实测结果-{directory.name}.zip"
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as archive:
        for name in ("events.jsonl", "app-events.jsonl", "summary.txt", "counters.jsonl"):
            if (directory / name).is_file():
                archive.write(directory / name, name)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CampusNet Guard 实机测试监控（只读）")
    parser.add_argument("--host", default="172.16.54.18", help="认证服务器地址（默认 172.16.54.18）")
    parser.add_argument("--port", type=int, default=80, help="认证服务器端口（默认 80）")
    parser.add_argument("--probe-domain", default="www.baidu.com", help="外网探测域名")
    parser.add_argument("--interval", type=float, default=1.0, help="采样间隔秒数")
    parser.add_argument("--out", type=Path, help="输出目录，默认 ~/campusnet-livetest/<时间>")
    launch = parser.add_mutually_exclusive_group()
    launch.add_argument("--launch-app", metavar="路径", help="由监控启动 App 可执行文件并记录它的输出；App 退出时监控自动收尾")
    launch.add_argument("--launch-source", action="store_true", help="启动项目内 GUI，记录实际认证套接字")
    parser.add_argument("--wait-gateway", action="store_true", help="等待物理网卡有网关且检测到指定校园网门户")
    parser.add_argument("--no-prompt", action="store_true", help="不询问学号（不打码学号）")
    parser.add_argument("--summarize", type=Path, metavar="目录",
                        help="不监控，只根据已有的 events.jsonl/counters.jsonl 重新生成总结（Windows 版输出也能用）")
    args = parser.parse_args(argv)

    if args.summarize:
        d = args.summarize
        events = [json.loads(x) for x in (d / "events.jsonl").read_text(encoding="utf-8-sig").splitlines() if x.strip()]
        counters = []
        cpath = d / "counters.jsonl"
        if cpath.exists():
            counters = [json.loads(x) for x in cpath.read_text(encoding="utf-8-sig").splitlines() if x.strip()]
        text = build_summary(events, counters, args.host, read_app_events(d))
        (d / "summary.txt").write_text(text, encoding="utf-8")
        print(text)
        return 0

    if sys.platform not in ("darwin", "win32"):
        print("这个监控只支持 macOS 和 Windows。", file=sys.stderr)
        return 2

    secrets: tuple[str, ...] = ()
    if not args.no_prompt:
        uid = getpass.getpass("学号（只用来给日志打码，不保存，可直接回车跳过）: ").strip()
        secrets = (uid,) if uid else ()

    out_dir = args.out or Path.home() / "campusnet-livetest" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any((out_dir / name).exists() for name in ("events.jsonl", "app-events.jsonl", "summary.txt")):
        parser.error("目录包含已有记录，请为本轮使用新目录。")
    mon = Monitor(out_dir, args.host, args.port, args.probe_domain, args.interval, secrets)

    def on_signal(signum, frame):
        mon.stop.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, on_signal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, on_signal)

    print(f"本次记录保存在 {out_dir}", flush=True)
    app = None
    exit_code = 0
    try:
        if args.wait_gateway:
            mon.state("监控状态", "等待校园网", show=False)
            mon.write_summary([])
            trigger = wait_for_gateway(mon)
            if trigger and not mon.stop.is_set():
                mon.state("启动原因", trigger)
            else:
                mon.stop.set()
                mon.state("监控状态", "等待已结束，未启动校园网守护。")
        if not mon.stop.is_set():
            mon.state("监控状态", "监控已启动。请先关闭守护窗口，再等监控保存结果。")
            try:
                mon.sample_once()  # Map source addresses before the first probe and GUI request.
            except Exception as exc:
                mon.emit("monitor_error", where="initial_sample", err=type(exc).__name__)
            if args.launch_source:
                worker = Path(__file__).with_name("trace_gui.py")
                app = subprocess.Popen([sys.executable, "-I", "-B", str(worker), str(out_dir.resolve())],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                mon.source_app = app
                print("已启动守护窗口。请在高级页选择账号并点“测试登录”。")
            elif args.launch_app:
                app = launch_app(args.launch_app, out_dir, secrets, mon.stop)
                print(f"已启动 App: {args.launch_app}")
            mon.run(app)
    finally:
        if app and app.poll() is None:
            mon.state("监控状态", "监控提前结束，守护窗口仍在运行。本次记录可能不完整。")
        elif app and app.returncode:
            mon.state("监控状态", f"守护程序异常退出，退出码 {app.returncode}。")
        elif app:
            mon.state("监控状态", "守护窗口已关闭。", show=False)
        path = mon.finish()
        print(f"\n监控结束。总结: {path}")
        print(f"完整记录: {out_dir}")
        if sys.platform == "win32":
            try:
                result_zip = package_results(out_dir)
            except OSError as exc:
                print(f"结果压缩失败（{type(exc).__name__}），请保留本次记录目录。")
                exit_code = 1
            else:
                print(f"请只发送这个结果包，勿发送程序目录。\n{result_zip}", flush=True)
                try:
                    subprocess.Popen(["explorer.exe", "/select,", str(result_zip.resolve())])
                except OSError:
                    print("请按 Win+R，输入 %USERPROFILE%\\campusnet-livetest 找到结果包。")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
