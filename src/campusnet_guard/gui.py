"""校园网守护的图形界面。第一次使用先验证账号，之后只看状态。"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from campusnet_guard import __version__
from campusnet_guard.dpi import apply_tk_scaling, enable_dpi_awareness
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
from campusnet_guard.theme import Palette, detect_appearance, palette_for


def _font_family(root: tk.Misc) -> str:
    families = set(tkfont.families(root))
    for name in (
        "PingFang SC",
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "Segoe UI",
        "Noto Sans CJK SC",
        "WenQuanYi Micro Hei",
        "Source Han Sans SC",
    ):
        if name in families:
            return name
    return str(tkfont.nametofont("TkDefaultFont").cget("family"))


def _install_fonts(family: str) -> None:
    for name, size in (("TkDefaultFont", 11), ("TkTextFont", 12), ("TkHeadingFont", 13)):
        try:
            tkfont.nametofont(name).configure(family=family, size=size)
        except tk.TclError:
            pass


def _apply_theme(root: tk.Misc, palette: Palette, family: str) -> ttk.Style:
    """clam 会听这些颜色。vista 和 aqua 会把自定义颜色丢掉。"""
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    flat = [
        ("Button.border", {"sticky": "nswe", "border": "1", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"}),
            ]}),
        ]}),
    ]
    style.configure(".", background=palette.bg, foreground=palette.ink, font=(family, 11))
    style.configure("TFrame", background=palette.bg)
    style.configure("Card.TFrame", background=palette.card)
    style.configure("Page.TLabel", background=palette.bg, foreground=palette.ink)
    style.configure("Title.TLabel", background=palette.bg, foreground=palette.ink, font=(family, 26, "bold"))
    style.configure("Subtle.TLabel", background=palette.bg, foreground=palette.muted, font=(family, 11))
    style.configure("CardTitle.TLabel", background=palette.card, foreground=palette.ink, font=(family, 18, "bold"))
    style.configure("Status.TLabel", background=palette.card, foreground=palette.ink, font=(family, 28, "bold"))
    style.configure("CardMuted.TLabel", background=palette.card, foreground=palette.muted, font=(family, 12))
    style.configure("CardInk.TLabel", background=palette.card, foreground=palette.ink, font=(family, 13))
    style.configure("Field.TLabel", background=palette.card, foreground=palette.muted, font=(family, 11))
    style.configure(
        "Primary.TButton",
        background=palette.accent,
        foreground=palette.on_accent,
        bordercolor=palette.accent,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        padding=(14, 12),
        font=(family, 13, "bold"),
        focuscolor=palette.accent,
    )
    style.map(
        "Primary.TButton",
        background=[
            ("pressed", palette.accent_press),
            ("active", palette.accent_hover),
            ("disabled", palette.line),
        ],
        foreground=[("disabled", palette.muted)],
        bordercolor=[
            ("pressed", palette.accent_press),
            ("active", palette.accent_hover),
            ("disabled", palette.line),
        ],
        lightcolor=[("pressed", palette.accent_press), ("active", palette.accent_hover), ("disabled", palette.line)],
        darkcolor=[("pressed", palette.accent_press), ("active", palette.accent_hover), ("disabled", palette.line)],
    )
    style.configure(
        "Secondary.TButton",
        background=palette.card,
        foreground=palette.ink,
        bordercolor=palette.line,
        lightcolor=palette.card,
        darkcolor=palette.card,
        padding=(14, 10),
        font=(family, 12),
        focuscolor=palette.card,
    )
    style.map(
        "Secondary.TButton",
        background=[("pressed", palette.line), ("active", palette.field), ("disabled", palette.card)],
        bordercolor=[("active", palette.accent), ("pressed", palette.accent)],
    )
    style.layout("Primary.TButton", flat)
    style.layout("Secondary.TButton", flat)
    style.configure(
        "TEntry",
        fieldbackground=palette.field,
        foreground=palette.ink,
        bordercolor=palette.line,
        lightcolor=palette.field,
        darkcolor=palette.field,
        padding=(12, 10),
        insertcolor=palette.ink,
    )
    style.map(
        "TEntry",
        bordercolor=[("focus", palette.accent)],
        lightcolor=[("focus", palette.field)],
        darkcolor=[("focus", palette.field)],
    )
    style.configure(
        "TCombobox",
        fieldbackground=palette.field,
        background=palette.card,
        foreground=palette.ink,
        bordercolor=palette.line,
        lightcolor=palette.field,
        darkcolor=palette.field,
        arrowcolor=palette.ink,
        padding=(12, 10),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", palette.field)],
        bordercolor=[("focus", palette.accent)],
        arrowcolor=[("disabled", palette.muted)],
    )
    style.configure("TCheckbutton", background=palette.bg, foreground=palette.ink, font=(family, 12))
    style.map("TCheckbutton", background=[("active", palette.bg)])
    style.configure("Card.TCheckbutton", background=palette.card, foreground=palette.ink, font=(family, 12))
    style.map("Card.TCheckbutton", background=[("active", palette.card)])
    root.option_add("*TCombobox*Listbox.background", palette.field)
    root.option_add("*TCombobox*Listbox.foreground", palette.ink)
    root.option_add("*TCombobox*Listbox.font", (family, 12))
    root.option_add("*TCombobox*Listbox.selectBackground", palette.accent)
    root.option_add("*TCombobox*Listbox.selectForeground", palette.on_accent)
    style.configure(
        "Vertical.TScrollbar",
        background=palette.card,
        troughcolor=palette.bg,
        bordercolor=palette.bg,
        arrowcolor=palette.ink,
    )
    style.map("Vertical.TScrollbar", background=[("active", palette.line), ("pressed", palette.line)])
    return style


def fitted_window(
    screen_w: int,
    screen_h: int,
    prefer_w: int = 480,
    prefer_h: int = 720,
) -> tuple[int, int]:
    """初始大小不超过可用屏幕的 85%，也不超过屏幕本身。"""
    height = min(prefer_h, max(1, int(screen_h * 0.85)))
    width = min(prefer_w, max(1, screen_w - 24 if screen_w > 24 else screen_w))
    if screen_w > 0:
        width = max(1, min(width, screen_w))
    if screen_h > 0:
        height = max(1, min(height, screen_h))
    return width, height


def minimum_size(width: int, height: int, prefer_w: int = 360, prefer_h: int = 420) -> tuple[int, int]:
    """最小尺寸大约 360×420，但不能比当前窗口还大。"""
    return min(prefer_w, max(1, width)), min(prefer_h, max(1, height))


def wheel_steps(delta: int, platform: str = "") -> int:
    """yview_scroll 的步数。正数把内容往下滚。"""
    if platform.lower().startswith("darwin"):
        if delta > 0:
            return -1
        if delta < 0:
            return 1
        return 0
    if delta == 0:
        return 0
    step = int(-delta / 120)
    if step == 0:
        step = -1 if delta > 0 else 1
    return step


class PageScroll(ttk.Frame):
    """主内容放进 Canvas，窗口矮于内容时可以滚动。"""

    def __init__(self, parent: tk.Misc, background: str) -> None:
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=background)
        self.canvas._page_canvas = True  # type: ignore[attr-defined]
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)

    def _on_inner(self, _event: tk.Event | None = None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all") or (0, 0, 0, 0))

    def _on_canvas(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)

    def refresh(self) -> None:
        self.inner.update_idletasks()
        self._on_inner()


class CampusNetApp(tk.Tk):
    def __init__(
        self,
        autostart: bool = False,
        start_checks: bool = True,
        appearance: str | None = None,
    ) -> None:
        enable_dpi_awareness()
        super().__init__()
        apply_tk_scaling(self)
        self.autostart_mode = autostart
        self.cfg = load_config()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.stop_watch = threading.Event()
        self.watch_thread: threading.Thread | None = None
        self.busy = False
        self._font = _font_family(self)
        _install_fonts(self._font)
        self.palette = palette_for(appearance if appearance is not None else detect_appearance())
        self.title(f"校园网守护 {__version__}")
        self.configure(bg=self.palette.bg)
        _apply_theme(self, self.palette, self._font)
        self._place_window()
        self._build()
        self._show_setup() if not self.cfg.has_accounts() else self._show_main()
        self._drain_after = self.after(150, self._drain)
        self.bind_all("<MouseWheel>", self._on_mousewheel)
        self.bind_all("<Button-4>", self._on_button4)
        self.bind_all("<Button-5>", self._on_button5)
        self.protocol("WM_DELETE_WINDOW", self._close)
        if start_checks and self.cfg.has_accounts():
            self.after(250, self._refresh_status)
            if autostart and self.cfg.auto_auth:
                self.after(400, self._start_watch)
                self.after(0, self.iconify)

    def _place_window(self) -> None:
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width, height = fitted_window(screen_w, screen_h)
        x = max(0, (screen_w - width) // 2)
        y = max(12, (screen_h - height) // 3)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(*minimum_size(width, height))
        self.resizable(True, True)

    def _page(self, parent: tk.Misc) -> ttk.Frame:
        page = ttk.Frame(parent, padding=(28, 26, 28, 24))
        page.pack(fill="both", expand=True)
        return page

    def _card(self, parent: tk.Misc) -> ttk.Frame:
        shell = tk.Frame(parent, bg=self.palette.line, highlightthickness=0, bd=0)
        inner = ttk.Frame(shell, style="Card.TFrame", padding=(22, 20))
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        shell.inner = inner  # type: ignore[attr-defined]
        return shell

    def _button(self, parent, text, command, primary=False):
        style_name = "Primary.TButton" if primary else "Secondary.TButton"
        return ttk.Button(parent, text=text, command=command, style=style_name)

    def _build(self) -> None:
        self.page_scroll = PageScroll(self, self.palette.bg)
        self.page_scroll.pack(fill="both", expand=True)
        self.body = self.page_scroll.inner
        self.setup_frame = ttk.Frame(self.body)
        self.main_frame = ttk.Frame(self.body)
        self._build_setup()
        self._build_main()

    def _heading(self, parent: ttk.Frame, eyebrow: str) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x")
        ttk.Label(row, text="校园网守护", style="Title.TLabel").pack(side="left", anchor="w")
        ttk.Label(row, text=__version__, style="Subtle.TLabel").pack(side="right", anchor="e", pady=(10, 0))
        ttk.Label(parent, text=eyebrow, style="Subtle.TLabel").pack(anchor="w", pady=(2, 0))

    def _build_setup(self) -> None:
        page = self._page(self.setup_frame)
        self._heading(page, "CampusNet Guard")
        shell = self._card(page)
        shell.pack(fill="x", pady=(22, 0))
        card = shell.inner  # type: ignore[attr-defined]
        ttk.Label(card, text="第一次使用", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="填写学号、密码和运营商。验证会向门户做一次真实登录，只有门户返回 success 并且外网探测通过才会保存。",
            style="CardMuted.TLabel",
            wraplength=360,
            justify="left",
        ).pack(anchor="w", pady=(8, 18))
        self.setup_user = tk.StringVar()
        self.setup_password = tk.StringVar()
        self.setup_service = tk.StringVar(value="电信")
        self.setup_host = tk.StringVar(value=DEFAULT_HOST)
        for label, variable, secret in (
            ("学号", self.setup_user, False),
            ("密码", self.setup_password, True),
        ):
            ttk.Label(card, text=label, style="Field.TLabel").pack(anchor="w")
            ttk.Entry(card, textvariable=variable, show="*" if secret else "", font=(self._font, 13)).pack(
                fill="x", pady=(6, 14),
            )
        ttk.Label(card, text="运营商", style="Field.TLabel").pack(anchor="w")
        ttk.Combobox(
            card, textvariable=self.setup_service, state="readonly",
            values=["电信", "移动", "联通", "校园网"], font=(self._font, 13),
        ).pack(fill="x", pady=(6, 20))
        self.setup_button = self._button(card, "验证并保存", self._verify_setup, primary=True)
        self.setup_button.pack(fill="x")
        self.setup_message = ttk.Label(
            card, text="", style="CardMuted.TLabel", wraplength=360, justify="left",
        )
        self.setup_message.pack(anchor="w", pady=(14, 0))

    def _build_main(self) -> None:
        page = self._page(self.main_frame)
        self._heading(page, "CampusNet Guard")
        shell = tk.Frame(page, bg=self.palette.line, highlightthickness=0, bd=0)
        shell.pack(fill="x", pady=(22, 0))
        row = tk.Frame(shell, bg=self.palette.card, highlightthickness=0, bd=0)
        row.pack(fill="both", expand=True, padx=1, pady=1)
        self.status_bar = tk.Frame(row, bg=self.palette.offline, width=6, highlightthickness=0, bd=0)
        self.status_bar.pack(side="left", fill="y")
        self.status_bar.pack_propagate(False)
        body = ttk.Frame(row, style="Card.TFrame", padding=(20, 18, 22, 18))
        body.pack(side="left", fill="both", expand=True)
        self.status_var = tk.StringVar(value="离线")
        self.status_label = ttk.Label(body, textvariable=self.status_var, style="Status.TLabel")
        self.status_label.pack(anchor="w")
        self.reason_var = tk.StringVar(value="还没有检测")
        ttk.Label(
            body, textvariable=self.reason_var, style="CardMuted.TLabel", wraplength=340, justify="left",
        ).pack(anchor="w", pady=(8, 14))
        tk.Frame(body, bg=self.palette.line, height=1, highlightthickness=0, bd=0).pack(fill="x")
        self.account_var = tk.StringVar(value="")
        ttk.Label(body, textvariable=self.account_var, style="CardInk.TLabel").pack(anchor="w", pady=(14, 2))

        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=(18, 0))
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)
        self.login_button = self._button(actions, "登录", self._login, primary=True)
        self.login_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.logout_button = self._button(actions, "注销", self._logout)
        self.logout_button.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self.auto_var = tk.BooleanVar(value=bool(self.cfg.auto_auth))
        ttk.Checkbutton(page, text="断线后自动重连", variable=self.auto_var, command=self._toggle_watch).pack(
            anchor="w", pady=(18, 0),
        )
        links = ttk.Frame(page)
        links.pack(fill="x", pady=(18, 0))
        links.columnconfigure(0, weight=1)
        links.columnconfigure(1, weight=1)
        self._button(links, "诊断", self._open_diagnostics).grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self._button(links, "设置", self._open_settings).grid(row=0, column=1, sticky="ew", padx=(8, 0))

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
        color = self.palette.tone(kind)
        self.status_var.set(title)
        self.reason_var.set(reason)
        self.status_label.configure(foreground=color)
        self.status_bar.configure(bg=color)

    def _flash(self, text: str, kind: str) -> None:
        self.setup_message.configure(text=text, foreground=self.palette.tone(kind))
        if getattr(self, "page_scroll", None) is not None:
            self.page_scroll.refresh()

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
            self._flash("请填写学号和密码。", "problem")
            return
        self._set_busy(True)
        self._flash("正在向门户验证…", "busy")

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
        self.destroy()

    def _wheel_target(self, event: tk.Event):
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except tk.TclError:
            return None
        while widget is not None:
            if isinstance(widget, tk.Text):
                return widget
            if getattr(widget, "_page_canvas", False):
                return widget
            widget = getattr(widget, "master", None)
        return None

    def _scroll_units(self, event: tk.Event, units: int) -> str | None:
        if not units:
            return None
        target = self._wheel_target(event)
        if target is None:
            return None
        try:
            target.yview_scroll(units, "units")
        except tk.TclError:
            return None
        return "break"

    def _on_mousewheel(self, event: tk.Event) -> str | None:
        return self._scroll_units(event, wheel_steps(int(getattr(event, "delta", 0) or 0), sys.platform))

    def _on_button4(self, event: tk.Event) -> str | None:
        return self._scroll_units(event, -1)

    def _on_button5(self, event: tk.Event) -> str | None:
        return self._scroll_units(event, 1)

    def destroy(self) -> None:
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            try:
                self.unbind_all(sequence)
            except tk.TclError:
                pass
        after_id = getattr(self, "_drain_after", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
            self._drain_after = None
        super().destroy()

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
                self._flash(result.error or "验证失败", "problem")
                return
            self.cfg = load_config()
            self.cfg.upsert_account(AccountConfig(
                user_id=user_id, password=password, service=service, host=host,
                user_index=getattr(result, "user_index", "") or "",
            ))
            if not save_config(self.cfg):
                self._flash("验证通过，但配置没有保存。", "problem")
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
        self.configure(bg=app.palette.bg)
        width, height = fitted_window(app.winfo_screenwidth(), app.winfo_screenheight(), 480, 640)
        self.geometry(f"{width}x{height}")
        self.minsize(*minimum_size(width, height))
        self.resizable(True, True)
        self.transient(app)
        scroll = PageScroll(self, app.palette.bg)
        scroll.pack(fill="both", expand=True)
        page = ttk.Frame(scroll.inner, padding=(24, 22))
        page.pack(fill="both", expand=True)
        ttk.Label(page, text="设置", style="Title.TLabel").pack(anchor="w")
        shell = app._card(page)
        shell.pack(fill="both", expand=True, pady=(18, 0))
        frame = shell.inner  # type: ignore[attr-defined]
        account = app.cfg.get_current_account()
        self.host = tk.StringVar(value=account.host if account else DEFAULT_HOST)
        self.scheme = tk.StringVar(value=(account.scheme if account else "http") or "http")
        ttk.Label(frame, text="认证服务器", style="Field.TLabel").pack(anchor="w")
        ttk.Entry(frame, textvariable=self.host, font=(app._font, 13)).pack(fill="x", pady=(6, 14))
        ttk.Label(frame, text="协议", style="Field.TLabel").pack(anchor="w")
        ttk.Combobox(
            frame, textvariable=self.scheme, values=["http", "https"], state="readonly", font=(app._font, 13),
        ).pack(fill="x", pady=(6, 8))
        ttk.Label(
            frame, text="https 会校验证书。校园网一般是 http，门户用 Location 跳转。",
            style="CardMuted.TLabel", wraplength=360, justify="left",
        ).pack(anchor="w", pady=(4, 14))
        self.startup = tk.BooleanVar(value=False)
        try:
            status = get_startup_status()
            self.startup.set(bool(status.enabled))
            startup_note = status.reason or status.location
        except StartupError as exc:
            startup_note = str(exc)
        ttk.Checkbutton(
            frame, text="开机后打开校园网守护", variable=self.startup, style="Card.TCheckbutton",
        ).pack(anchor="w")
        ttk.Label(frame, text=startup_note, style="CardMuted.TLabel", wraplength=360, justify="left").pack(
            anchor="w", pady=(6, 0),
        )
        ttk.Label(frame, text=f"配置文件\n{config_path()}", style="CardMuted.TLabel", justify="left").pack(
            anchor="w", pady=(16, 16),
        )
        app._button(frame, "保存设置", self._save, primary=True).pack(fill="x")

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
            ttk.Label(self, text=str(exc), foreground=self.app.palette.problem).pack()
            return
        save_config(cfg)
        self.app.cfg = load_config()
        self.app._show_main()
        self.destroy()


class DiagnosticsWindow(tk.Toplevel):
    def __init__(self, app: CampusNetApp, preset: str | None = None) -> None:
        super().__init__(app)
        self.app = app
        palette = app.palette
        self.title("诊断")
        self.configure(bg=palette.bg)
        width, height = fitted_window(app.winfo_screenwidth(), app.winfo_screenheight(), 720, 640)
        self.geometry(f"{width}x{height}")
        self.minsize(*minimum_size(width, height))
        self.resizable(True, True)
        page = ttk.Frame(self, padding=(24, 22, 24, 16))
        page.pack(fill="both", expand=True)
        ttk.Label(page, text="诊断", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            page,
            text="只查看网卡、路由、解析结果和代理。这里的命令需要你自己复制执行，程序不会改系统网络。",
            style="Subtle.TLabel",
            wraplength=620,
            justify="left",
        ).pack(anchor="w", pady=(6, 16))
        log_row = ttk.Frame(page)
        log_row.pack(fill="both", expand=True)
        log_scroll = ttk.Scrollbar(log_row, orient="vertical")
        self.text = tk.Text(
            log_row, wrap="word", bg=palette.field, fg=palette.ink, insertbackground=palette.ink,
            relief="flat", highlightthickness=1, highlightbackground=palette.line, highlightcolor=palette.accent,
            font=(app._font, 12), padx=16, pady=14, bd=0, yscrollcommand=log_scroll.set,
        )
        log_scroll.configure(command=self.text.yview)
        log_scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self._queue: queue.Queue[str] = queue.Queue()
        app._button(page, "重新诊断", self._load).pack(fill="x", pady=(16, 0))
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
