"""校园网守护的图形界面。第一次使用先验证账号，之后只看状态。"""

from __future__ import annotations

import argparse
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from campusnet_guard import __version__
from campusnet_guard.auth_service import login_account, login_plain, logout_host
from campusnet_guard.config import (
    AccountConfig,
    config_path,
    load as load_config,
    save as save_config,
)
from campusnet_guard.constants import DEFAULT_HOST, SERVICE_NAMES, SERVICE_VALUES
from campusnet_guard.eportal.backoff import RetryPolicy
from campusnet_guard.network import assess_connectivity
from campusnet_guard.netpath import collect_host_path
from campusnet_guard.startup import StartupError, disable_startup, enable_startup, get_startup_status

NAVY = "#12324d"
BG = "#e7eef2"
CARD = "#ffffff"
INK = "#1c2430"
MUTED = "#5c6b7a"
LINE = "#d5dee6"
ONLINE = "#0f7b4a"
OFFLINE = "#c05621"
BUSY = "#1d4e89"
PROBLEM = "#b42318"
COLORS = {"online": ONLINE, "offline": OFFLINE, "busy": BUSY, "problem": PROBLEM}


def _font_family(root: tk.Misc) -> str:
    families = set(tkfont.families(root))
    for name in (
        "PingFang SC",
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "Noto Sans CJK SC",
        "WenQuanYi Micro Hei",
        "Source Han Sans SC",
    ):
        if name in families:
            return name
    return str(tkfont.nametofont("TkDefaultFont").cget("family"))


class CampusNetApp(tk.Tk):
    def __init__(self, autostart: bool = False, start_checks: bool = True) -> None:
        super().__init__()
        self.autostart_mode = autostart
        self.cfg = load_config()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.stop_watch = threading.Event()
        self.watch_thread: threading.Thread | None = None
        self.busy = False
        self._font = _font_family(self)
        self.title(f"校园网守护 {__version__}")
        self.configure(bg=BG)
        self._place_window()
        self._build()
        self._show_setup() if not self.cfg.has_accounts() else self._show_main()
        self._drain_after = self.after(150, self._drain)
        self.protocol("WM_DELETE_WINDOW", self._close)
        if start_checks and self.cfg.has_accounts():
            self.after(250, self._refresh_status)
            if autostart and self.cfg.auto_auth:
                self.after(400, self._start_watch)
                self.after(0, self.iconify)

    def _place_window(self) -> None:
        width, height = 520, 640
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        if screen_w < 560:
            width = max(420, screen_w - 24)
        if screen_h < 700:
            height = max(520, screen_h - 48)
        x = max(0, (screen_w - width) // 2)
        y = max(12, (screen_h - height) // 3)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(420, 520)

    def _build(self) -> None:
        self.header = tk.Frame(self, bg=NAVY, padx=22, pady=18)
        self.header.pack(fill="x")
        tk.Label(
            self.header, text="校园网守护", bg=NAVY, fg="white",
            font=(self._font, 22, "bold"),
        ).pack(anchor="w")
        tk.Label(
            self.header, text="CampusNet Guard", bg=NAVY, fg="#c5d4e4",
            font=(self._font, 11),
        ).pack(anchor="w")

        self.body = tk.Frame(self, bg=BG, padx=18, pady=16)
        self.body.pack(fill="both", expand=True)
        self.setup_frame = tk.Frame(self.body, bg=BG)
        self.main_frame = tk.Frame(self.body, bg=BG)
        self._build_setup()
        self._build_main()

    def _card(self, parent: tk.Misc) -> tk.Frame:
        outer = tk.Frame(parent, bg=BG)
        card = tk.Frame(outer, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=18, pady=16)
        card.pack(fill="both", expand=True)
        outer.card = card  # type: ignore[attr-defined]
        return outer

    def _button(self, parent, text, command, primary=False):
        bg = BUSY if primary else "#e8eef5"
        fg = "white" if primary else NAVY
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg,
            activebackground=NAVY if primary else LINE, activeforeground="white" if primary else INK,
            relief="flat", bd=0, padx=14, pady=10, font=(self._font, 12, "bold"),
            cursor="hand2",
        )

    def _entry(self, parent, variable, secret=False):
        return tk.Entry(
            parent, textvariable=variable, show="*" if secret else "",
            relief="flat", bg="#f7fafc", fg=INK, insertbackground=INK,
            highlightthickness=1, highlightbackground=LINE, highlightcolor=BUSY,
            font=(self._font, 12),
        )

    def _build_setup(self) -> None:
        card_wrap = self._card(self.setup_frame)
        card_wrap.pack(fill="both", expand=True)
        card = card_wrap.card  # type: ignore[attr-defined]
        tk.Label(card, text="第一次使用", bg=CARD, fg=INK, font=(self._font, 16, "bold")).pack(anchor="w")
        tk.Label(
            card,
            text="填写学号、密码和运营商。验证会向门户做一次真实登录，只有门户返回 success 并且外网探测通过才会保存。",
            bg=CARD, fg=MUTED, font=(self._font, 10), wraplength=420, justify="left",
        ).pack(anchor="w", pady=(6, 14))
        self.setup_user = tk.StringVar()
        self.setup_password = tk.StringVar()
        self.setup_service = tk.StringVar(value="电信")
        self.setup_host = tk.StringVar(value=DEFAULT_HOST)
        for label, variable, secret in (
            ("学号", self.setup_user, False),
            ("密码", self.setup_password, True),
        ):
            tk.Label(card, text=label, bg=CARD, fg=MUTED, font=(self._font, 10)).pack(anchor="w")
            self._entry(card, variable, secret).pack(fill="x", pady=(2, 10), ipady=6)
        tk.Label(card, text="运营商", bg=CARD, fg=MUTED, font=(self._font, 10)).pack(anchor="w")
        service = ttk.Combobox(card, textvariable=self.setup_service, state="readonly",
                               values=["电信", "移动", "联通", "校园网"], font=(self._font, 12))
        service.pack(fill="x", pady=(2, 14), ipady=3)
        self.setup_button = self._button(card, "验证并保存", self._verify_setup, primary=True)
        self.setup_button.pack(fill="x")
        self.setup_message = tk.Label(card, text="", bg=CARD, fg=PROBLEM, font=(self._font, 10),
                                      wraplength=420, justify="left")
        self.setup_message.pack(anchor="w", pady=(10, 0))

    def _build_main(self) -> None:
        card_wrap = self._card(self.main_frame)
        card_wrap.pack(fill="both", expand=True)
        card = card_wrap.card  # type: ignore[attr-defined]
        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x")
        self.status_dot = tk.Canvas(top, width=18, height=18, bg=CARD, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 8))
        self._dot = self.status_dot.create_oval(2, 2, 16, 16, fill=OFFLINE, outline="")
        self.status_var = tk.StringVar(value="离线")
        tk.Label(top, textvariable=self.status_var, bg=CARD, fg=INK, font=(self._font, 20, "bold")).pack(side="left")
        self.reason_var = tk.StringVar(value="还没有检测")
        tk.Label(card, textvariable=self.reason_var, bg=CARD, fg=MUTED, font=(self._font, 11),
                 wraplength=430, justify="left").pack(anchor="w", pady=(10, 8))
        self.account_var = tk.StringVar(value="")
        tk.Label(card, textvariable=self.account_var, bg=CARD, fg=INK, font=(self._font, 12)).pack(anchor="w", pady=(0, 16))
        actions = tk.Frame(card, bg=CARD)
        actions.pack(fill="x")
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)
        self.login_button = self._button(actions, "登录", self._login, primary=True)
        self.login_button.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.logout_button = self._button(actions, "注销", self._logout)
        self.logout_button.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.auto_var = tk.BooleanVar(value=bool(self.cfg.auto_auth))
        tk.Checkbutton(
            card, text="断线后自动重连", variable=self.auto_var, command=self._toggle_watch,
            bg=CARD, fg=INK, activebackground=CARD, selectcolor=CARD, font=(self._font, 11),
        ).pack(anchor="w", pady=(16, 8))
        links = tk.Frame(card, bg=CARD)
        links.pack(fill="x", pady=(12, 0))
        self._button(links, "诊断", self._open_diagnostics).pack(side="left")
        self._button(links, "设置", self._open_settings).pack(side="left", padx=(8, 0))

    def _show_setup(self) -> None:
        self.main_frame.pack_forget()
        self.setup_frame.pack(fill="both", expand=True)

    def _show_main(self) -> None:
        self.setup_frame.pack_forget()
        self.main_frame.pack(fill="both", expand=True)
        account = self.cfg.get_current_account()
        if account:
            carrier = SERVICE_NAMES.get(account.service, account.service)
            self.account_var.set(f"{account.user_id}  ·  {carrier}")
        else:
            self.account_var.set("还没有账号")

    def _set_status(self, title: str, reason: str, kind: str) -> None:
        self.status_var.set(title)
        self.reason_var.set(reason)
        self.status_dot.itemconfigure(self._dot, fill=COLORS.get(kind, OFFLINE))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (getattr(self, "login_button", None), getattr(self, "logout_button", None),
                       getattr(self, "setup_button", None)):
            if button is not None:
                button.configure(state=state)

    def _current_account(self) -> AccountConfig | None:
        self.cfg = load_config()
        return self.cfg.get_current_account()

    def _verify_setup(self) -> None:
        user_id = self.setup_user.get().strip()
        password = self.setup_password.get()
        service = SERVICE_VALUES.get(self.setup_service.get(), "DX")
        host = self.setup_host.get().strip() or DEFAULT_HOST
        if not user_id or not password:
            self.setup_message.configure(text="请填写学号和密码。")
            return
        self._set_busy(True)
        self.setup_message.configure(text="正在向门户验证…", fg=BUSY)

        def work() -> None:
            result = login_plain(user_id, password, service, host, max_session_attempts=1, request_retries=0)
            self.events.put(("setup", (result, user_id, password, service, host)))

        threading.Thread(target=work, daemon=True).start()

    def _login(self) -> None:
        account = self._current_account()
        if not account or not account.password:
            self._set_status("有问题", "没有可用的密码，请到设置里重新添加账号。", "problem")
            return
        self._set_busy(True)
        self._set_status("正在认证", "正在从物理网卡访问门户…", "busy")

        def work() -> None:
            result = login_account(account, max_session_attempts=1, request_retries=0)
            self.events.put(("login", result))

        threading.Thread(target=work, daemon=True).start()

    def _logout(self) -> None:
        account = self._current_account()
        host = account.host if account else DEFAULT_HOST
        user_index = account.user_index if account else ""
        scheme = account.scheme if account else "http"
        self._set_busy(True)
        self._set_status("正在认证", "正在注销…", "busy")

        def work() -> None:
            result = logout_host(host, user_index=user_index, scheme=scheme)
            self.events.put(("logout", result))

        threading.Thread(target=work, daemon=True).start()

    def _refresh_status(self) -> None:
        account = self._current_account()
        source = ""

        def work() -> None:
            report = assess_connectivity(timeout=3.0, source_ip=source or None)
            self.events.put(("status", report))

        threading.Thread(target=work, daemon=True).start()

    def _toggle_watch(self) -> None:
        self.cfg.auto_auth = bool(self.auto_var.get())
        save_config(self.cfg)
        if self.auto_var.get():
            self._start_watch()
        else:
            self._stop_watch()

    def _start_watch(self) -> None:
        if self.watch_thread and self.watch_thread.is_alive():
            return
        self.stop_watch.clear()
        self.watch_thread = threading.Thread(target=self._watch_loop, daemon=True)
        self.watch_thread.start()

    def _stop_watch(self) -> None:
        self.stop_watch.set()

    def _watch_loop(self) -> None:
        policy = RetryPolicy()
        while not self.stop_watch.is_set():
            account = self._current_account()
            if not account or not account.password:
                self.events.put(("watch-status", ("有问题", "没有可用账号，自动重连已停。", "problem")))
                return
            report = assess_connectivity(timeout=3.0)
            if report.online:
                policy.note_success()
                self.events.put(("watch-status", ("在线", report.detail, "online")))
                self.stop_watch.wait(10)
                continue
            if policy.is_paused(time.monotonic()):
                self.events.put(("watch-status", (
                    "有问题",
                    "门户连续拒绝登录，已暂停自动重连，避免账号被锁。",
                    "problem",
                )))
                self.stop_watch.wait(min(30, policy.remaining_pause(time.monotonic()) or 30))
                continue
            self.events.put(("watch-status", ("正在认证", "网络不可用，正在重新登录…", "busy")))
            result = login_account(account, max_session_attempts=1, request_retries=0)
            if result.success:
                policy.note_success()
                self._store_index(account.user_id, getattr(result, "user_index", ""))
                self.events.put(("watch-status", ("在线", "已重新登录。", "online")))
            elif getattr(result, "rejected", False):
                policy.note_rejection(time.monotonic())
                self.events.put(("watch-status", ("有问题", result.error or "门户拒绝了登录", "problem")))
            else:
                policy.note_network_failure()
                self.events.put(("watch-status", ("有问题", result.error or "登录失败", "problem")))
                self.stop_watch.wait(policy.network_delay())
                continue
            self.stop_watch.wait(10)

    def _store_index(self, user_id: str, user_index: str) -> None:
        if not user_id or not user_index:
            return
        cfg = load_config()
        raw = cfg.accounts.get(user_id)
        if not raw or raw.get("user_index") == user_index:
            return
        raw["user_index"] = user_index
        save_config(cfg)

    def _open_settings(self) -> None:
        SettingsWindow(self)

    def _open_diagnostics(self, preset: str | None = None) -> None:
        DiagnosticsWindow(self, preset=preset)

    def _close(self) -> None:
        self._stop_watch()
        after_id = getattr(self, "_drain_after", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
        self.destroy()

    def _drain(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._apply_event(kind, payload)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._drain_after = self.after(150, self._drain)

    def _apply_event(self, kind: str, payload) -> None:
        if kind == "setup":
            result, user_id, password, service, host = payload
            self._set_busy(False)
            if not result.success:
                self.setup_message.configure(text=result.error or "验证失败", fg=PROBLEM)
                return
            self.cfg = load_config()
            self.cfg.upsert_account(AccountConfig(
                user_id=user_id, password=password, service=service, host=host,
                user_index=getattr(result, "user_index", "") or "",
            ))
            if not save_config(self.cfg):
                self.setup_message.configure(text="验证通过，但配置没有保存。", fg=PROBLEM)
                return
            self._show_main()
            self._set_status("在线", "验证通过，账号已保存。", "online")
        elif kind == "login":
            self._set_busy(False)
            if payload.success:
                account = self._current_account()
                if account:
                    self._store_index(account.user_id, getattr(payload, "user_index", ""))
                self._set_status("在线", payload.message or "登录成功", "online")
            else:
                self._set_status("有问题", payload.error or "登录失败", "problem")
        elif kind == "logout":
            self._set_busy(False)
            if payload.success:
                self._set_status("离线", "已注销。", "offline")
            else:
                self._set_status("有问题", payload.error or "注销失败", "problem")
        elif kind == "status":
            if self.busy:
                return
            if payload.online:
                self._set_status("在线", payload.detail, "online")
            else:
                self._set_status("离线", payload.detail, "offline")
        elif kind == "watch-status":
            title, reason, tone = payload
            if not self.busy:
                self._set_status(title, reason, tone)


class SettingsWindow(tk.Toplevel):
    def __init__(self, app: CampusNetApp) -> None:
        super().__init__(app)
        self.app = app
        self.title("设置")
        self.configure(bg=BG)
        self.geometry("460x520")
        self.transient(app)
        account = app.cfg.get_current_account()
        frame = tk.Frame(self, bg=CARD, padx=16, pady=16, highlightbackground=LINE, highlightthickness=1)
        frame.pack(fill="both", expand=True, padx=16, pady=16)
        tk.Label(frame, text="设置", bg=CARD, fg=INK, font=(app._font, 16, "bold")).pack(anchor="w")
        self.host = tk.StringVar(value=account.host if account else DEFAULT_HOST)
        self.scheme = tk.StringVar(value=(account.scheme if account else "http") or "http")
        tk.Label(frame, text="认证服务器", bg=CARD, fg=MUTED).pack(anchor="w", pady=(12, 0))
        tk.Entry(frame, textvariable=self.host, font=(app._font, 11)).pack(fill="x", pady=(2, 8))
        tk.Label(frame, text="协议", bg=CARD, fg=MUTED).pack(anchor="w")
        ttk.Combobox(frame, textvariable=self.scheme, values=["http", "https"], state="readonly").pack(fill="x")
        tk.Label(
            frame, text="https 会校验证书。校园网一般是 http，门户用 Location 跳转。",
            bg=CARD, fg=MUTED, wraplength=380, justify="left",
        ).pack(anchor="w", pady=(6, 10))
        self.startup = tk.BooleanVar(value=False)
        try:
            status = get_startup_status()
            self.startup.set(bool(status.enabled))
            startup_note = status.reason or status.location
        except StartupError as exc:
            startup_note = str(exc)
        tk.Checkbutton(frame, text="开机后打开校园网守护", variable=self.startup,
                       bg=CARD, activebackground=CARD, font=(app._font, 11)).pack(anchor="w")
        tk.Label(frame, text=startup_note, bg=CARD, fg=MUTED, wraplength=380, justify="left").pack(anchor="w")
        tk.Label(frame, text=f"配置文件\n{config_path()}", bg=CARD, fg=MUTED, justify="left").pack(anchor="w", pady=(12, 8))
        app._button(frame, "保存设置", self._save, primary=True).pack(fill="x", pady=(8, 0))

    def _save(self) -> None:
        cfg = load_config()
        account = cfg.get_current_account()
        if account:
            raw = cfg.accounts.get(account.user_id, {})
            raw["host"] = self.host.get().strip() or DEFAULT_HOST
            raw["scheme"] = self.scheme.get() or "http"
            cfg.accounts[account.user_id] = raw
        try:
            if self.startup.get():
                enable_startup(mode="gui")
                cfg.auto_start = True
            else:
                disable_startup()
                cfg.auto_start = False
        except StartupError as exc:
            tk.Label(self, text=str(exc), fg=PROBLEM, bg=BG).pack()
            return
        save_config(cfg)
        self.app.cfg = load_config()
        self.app._show_main()
        self.destroy()


class DiagnosticsWindow(tk.Toplevel):
    def __init__(self, app: CampusNetApp, preset: str | None = None) -> None:
        super().__init__(app)
        self.app = app
        self.title("诊断")
        self.configure(bg=BG)
        self.geometry("640x560")
        header = tk.Frame(self, bg=NAVY, padx=16, pady=12)
        header.pack(fill="x")
        tk.Label(header, text="诊断", bg=NAVY, fg="white", font=(app._font, 16, "bold")).pack(anchor="w")
        tk.Label(
            header,
            text="只查看网卡、路由、解析结果和代理。这里的命令需要你自己复制执行，程序不会改系统网络。",
            bg=NAVY, fg="#d5e2ee", font=(app._font, 10), wraplength=580, justify="left",
        ).pack(anchor="w", pady=(4, 0))
        self.text = tk.Text(self, wrap="word", bg=CARD, fg=INK, relief="flat", font=(app._font, 11), padx=12, pady=12)
        self.text.pack(fill="both", expand=True, padx=12, pady=12)
        self._queue: queue.Queue[str] = queue.Queue()
        app._button(self, "重新诊断", self._load).pack(pady=(0, 12))
        if preset is not None:
            self._fill(preset)
        else:
            self._load()

    def _fill(self, content: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", content)
        self.text.configure(state="disabled")

    def _load(self) -> None:
        self._fill("正在查看路由和网卡…")
        account = self.app.cfg.get_current_account()
        host = account.host if account else DEFAULT_HOST
        scheme = account.scheme if account else "http"

        def work() -> None:
            choice = collect_host_path(host, 443 if scheme == "https" else 80)
            self._queue.put("\n".join(choice.lines))

        threading.Thread(target=work, daemon=True).start()
        self.after(200, self._pull)

    def _pull(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self._fill(self._queue.get_nowait())
        except queue.Empty:
            self.after(200, self._pull)


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--autostart", action="store_true")
    args, _unknown = parser.parse_known_args()
    app = CampusNetApp(autostart=args.autostart)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
