"""Tkinter 图形界面入口。"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk
from datetime import datetime
import argparse

from cyber_lobster import __version__
from cyber_lobster.config import (
    AccountConfig,
    config_path,
    default_config_path,
    load as load_config,
    reset_config_path,
    save as save_config,
    set_config_path,
)
from cyber_lobster.auth_service import (
    login_account,
    login_plain,
    logout_host,
    password_available,
)
from cyber_lobster.constants import DEFAULT_HOST, SERVICE_NAMES, SERVICE_VALUES
from cyber_lobster.gui_messages import login_failure, network_messages
from cyber_lobster.network import check_connectivity, wait_online
from cyber_lobster.network_environment import collect_network_environment_report
from cyber_lobster.startup import (
    StartupError,
    disable_startup,
    enable_startup,
    get_startup_status,
)


class CyberLobsterGUI(tk.Tk):
    def __init__(self, autostart: bool = False) -> None:
        super().__init__()
        self.title(f"CampusNet Guard {__version__}")
        self._configure_display()

        self.autostart_mode = autostart
        self.cfg = load_config()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.stop_event = threading.Event()
        self.watch_thread: threading.Thread | None = None
        self.worker_busy = False
        self._checking_network = False
        self._last_network_lines: tuple[str, ...] = ()

        self.status_var = tk.StringVar(value="状态: 等待检测")
        self.account_var = tk.StringVar(value="")
        self.current_account_var = tk.StringVar(value="未添加账号")
        self.interval_var = tk.IntVar(value=10)
        self.timeout_var = tk.DoubleVar(value=3.0)
        self.storage_var = tk.StringVar(value=config_path())
        self.auto_auth_var = tk.BooleanVar(value=bool(self.cfg.auto_auth))
        self.startup_var = tk.BooleanVar(value=False)
        self.startup_status_var = tk.StringVar(value="正在读取开机自启动状态...")

        self._build_ui()
        self._refresh_accounts()
        self._refresh_startup_state()
        startup_account = self.cfg.get_current_account()
        if self.autostart_mode and self.cfg.auto_auth and startup_account and startup_account.password:
            self.after(0, self.iconify)
        if not self.cfg.account_ids():
            self._log("程序已启动，请先到“高级”页添加校园网账号。")
        elif self.autostart_mode:
            self._log("已随开机启动，正在检查配置和网络。")
        else:
            self._log("程序已启动，正在检查网络。")
        self.after(200, self._drain_events)
        self.after(300, self._initial_check)
        self.after(900, self._maybe_autostart_watch)

    # ----- UI -----

    def _configure_display(self) -> None:
        """Fit the window and widget metrics to small or HiDPI desktops."""
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width = max(600, min(900, screen_width - 40))
        height = max(440, min(620, screen_height - 90))
        x = max(0, (screen_width - width) // 2)
        y = max(20, (screen_height - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(min(680, width), min(440, height))

        default_font = tkfont.nametofont("TkDefaultFont")
        family = str(default_font.cget("family"))
        default_size = abs(int(default_font.cget("size")))
        self.title_font = tkfont.Font(
            self,
            family=family,
            size=max(13, default_size + 3),
            weight="bold",
        )
        self.bold_font = tkfont.Font(
            self,
            family=family,
            size=max(10, default_size),
            weight="bold",
        )
        self.section_font = tkfont.Font(
            self,
            family=family,
            size=max(11, default_size + 1),
            weight="bold",
        )

        style = ttk.Style(self)
        if style.theme_use() in {"default", "classic"} and "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(
            "Treeview",
            rowheight=max(28, default_font.metrics("linespace") + 10),
        )

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self, padding=(14, 12, 14, 8))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)

        ttk.Label(
            header,
            text="CampusNet Guard 校园网守护",
            font=self.title_font,
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(header, textvariable=self.status_var).grid(row=1, column=0, sticky="w", pady=(4, 0))

        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

        self._build_home_tab()
        self._build_accounts_tab()
        self._build_settings_tab()
        self._build_help_tab()

    def _build_home_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="主页")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)

        top = ttk.LabelFrame(tab, text="当前账号", padding=12)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="账号").grid(row=0, column=0, sticky="w")
        ttk.Label(top, textvariable=self.current_account_var, font=self.bold_font).grid(
            row=0,
            column=1,
            sticky="w",
            padx=(10, 0),
        )

        actions = ttk.Frame(tab)
        actions.grid(row=1, column=0, sticky="ew", pady=12)
        for i in range(4):
            actions.columnconfigure(i, weight=1)

        self.start_button = ttk.Button(actions, text="开始守护", command=self._start_watch)
        self.start_button.grid(row=0, column=0, sticky="ew", padx=4)
        self.stop_button = ttk.Button(actions, text="停止守护", command=self._stop_watch, state="disabled")
        self.stop_button.grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(actions, text="注销下线", command=self._logout_current).grid(row=0, column=2, sticky="ew", padx=4)
        self.check_button = ttk.Button(actions, text="检测网络", command=self._check_network_async)
        self.check_button.grid(row=0, column=3, sticky="ew", padx=4)

        log_frame = ttk.LabelFrame(tab, text="运行日志", padding=8)
        log_frame.grid(row=2, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self.log_text = tk.Text(log_frame, height=14, wrap="word", state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scroll.set)

    def _build_accounts_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="高级")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        ttk.Label(
            tab,
            text="账号与高级设置：首次使用在这里添加账号；普通用户通常只需要保留一个账号。",
            wraplength=680,
        ).grid(row=0, column=0, sticky="w", pady=(0, 10))

        self.accounts_tree = ttk.Treeview(
            tab,
            columns=("user_id", "service", "host", "storage"),
            show="headings",
            selectmode="browse",
        )
        self.accounts_tree.heading("user_id", text="账号")
        self.accounts_tree.heading("service", text="运营商")
        self.accounts_tree.heading("host", text="认证服务器")
        self.accounts_tree.heading("storage", text="密码存储")
        self.accounts_tree.column("user_id", width=170)
        self.accounts_tree.column("service", width=90, anchor="center")
        self.accounts_tree.column("host", width=180)
        self.accounts_tree.column("storage", width=140, anchor="center")
        self.accounts_tree.grid(row=1, column=0, sticky="nsew")

        buttons = ttk.Frame(tab)
        buttons.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="添加账号", command=self._open_add_account).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="设为当前", command=self._set_tree_current).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="测试登录", command=self._verify_tree_account).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="删除账号", command=self._delete_tree_account).pack(side="left")

    def _build_settings_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="设置")
        tab.columnconfigure(1, weight=1)

        ttk.Label(tab, text="检测间隔（秒）").grid(row=0, column=0, sticky="w", pady=6)
        ttk.Spinbox(tab, from_=3, to=300, textvariable=self.interval_var, width=10).grid(row=0, column=1, sticky="w", pady=6)

        ttk.Label(tab, text="检测超时（秒）").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Spinbox(tab, from_=1, to=30, increment=0.5, textvariable=self.timeout_var, width=10).grid(row=1, column=1, sticky="w", pady=6)

        ttk.Separator(tab).grid(row=2, column=0, columnspan=3, sticky="ew", pady=12)

        ttk.Label(tab, text="自动运行").grid(row=3, column=0, sticky="w", pady=6)
        ttk.Checkbutton(
            tab,
            text="程序启动后自动开始守护",
            variable=self.auto_auth_var,
            command=self._toggle_auto_auth,
        ).grid(row=3, column=1, sticky="w", padx=(10, 0), pady=6)

        self.startup_check = ttk.Checkbutton(
            tab,
            text="开机后自动运行并守护校园网",
            variable=self.startup_var,
            command=self._toggle_startup,
        )
        self.startup_check.grid(row=4, column=1, sticky="w", padx=(10, 0), pady=6)
        ttk.Label(tab, textvariable=self.startup_status_var, wraplength=560).grid(
            row=5,
            column=1,
            columnspan=2,
            sticky="w",
            padx=(10, 0),
            pady=(0, 6),
        )

        ttk.Separator(tab).grid(row=6, column=0, columnspan=3, sticky="ew", pady=12)

        ttk.Label(tab, text="账号配置位置").grid(row=7, column=0, sticky="w", pady=6)
        ttk.Entry(tab, textvariable=self.storage_var, state="readonly").grid(row=7, column=1, sticky="ew", padx=(10, 8), pady=6)
        ttk.Button(tab, text="选择位置", command=self._choose_storage).grid(row=7, column=2, pady=6)
        ttk.Button(tab, text="恢复默认位置", command=self._reset_storage).grid(row=8, column=1, sticky="w", padx=(10, 0), pady=6)

        note = (
            "普通用户无需修改保存位置。账号信息默认和程序位置分离，"
            "密码由当前系统用户保护，换电脑后需要重新输入密码。"
        )
        ttk.Label(tab, text=note, wraplength=620).grid(row=9, column=0, columnspan=3, sticky="w", pady=(12, 0))

    def _build_help_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(tab, text="帮助")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)

        text = tk.Text(
            tab,
            wrap="word",
            state="normal",
            padx=18,
            pady=14,
            borderwidth=0,
            font=tkfont.nametofont("TkDefaultFont"),
        )
        text.tag_configure("title", font=self.title_font, spacing3=10)
        text.tag_configure("section", font=self.section_font, spacing1=10, spacing3=6)
        self._insert_help(text)
        text.configure(state="disabled")
        text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(tab, orient="vertical", command=text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=scroll.set)

    # ----- Accounts -----

    def _insert_help(self, text: tk.Text) -> None:
        sections = [
            ("title", "CampusNet Guard 使用说明\n"),
            ("section", "第一次使用\n"),
            ("body", "1. 先连学校 Wi-Fi 或网线，再点“高级 → 添加账号”。\n"),
            ("body", "2. 核对学校的认证服务器，选与登录页相同的运营商，填学号和密码。点“保存并验证”会尝试真实登录，可能影响同账号的其他设备。\n"),
            ("body", "3. 验证通过后，回“主页”点“检测网络”。需要自动重连再点“开始守护”，保持窗口运行。\n\n"),
            ("body", "想开机后无感运行：打开“设置”页，勾选“开机后自动运行并守护校园网”。配置正常时会自动守护，配置缺失时才弹出窗口提醒。\n\n"),
            ("section", "主页按钮是什么意思\n"),
            ("body", "开始守护：开启后台检测，断网后自动登录。\n"),
            ("body", "停止守护：暂停自动重连，保留当前网络会话。\n"),
            ("body", "注销下线：先停止守护再操作。共享网络时可能让其他人断网。\n"),
            ("body", "检测网络：只检查外网状态，不会登录账号。\n\n"),
            ("section", "如何测试或切换账号\n"),
            ("body", "在“高级”选中账号，点“测试登录”会尝试真实登录。要切换账号，先停止守护，再选中账号点“设为当前”。\n\n"),
            ("section", "账号和密码保存在哪里\n"),
            ("body", "账号配置默认保存在当前系统用户的数据目录，不跟着程序走。\n"),
            ("body", "密码不会明文保存；Windows 使用 DPAPI，macOS 和 Linux 使用当前用户的本地密钥保护。\n"),
            ("body", "需要改保存位置时，打开“设置”页选择文件夹。普通用户一般不用改。\n\n"),
            ("section", "出问题先看这里\n"),
            ("body", "未取得登录参数：若已能上网，等下次需要认证时再登录。若无法上网，先检查学校登录页。\n"),
            ("body", "认证被拒绝：请先核对运营商、账号状态和在线设备上限。反馈时遮住账号、服务器和地址。\n"),
            ("body", "换电脑后不能读取密码：这是正常的安全保护，重新添加账号即可。\n"),
        ]
        for tag, content in sections:
            text.insert("end", content, tag if tag != "body" else None)

    def _refresh_accounts(self) -> None:
        ids = self.cfg.account_ids()
        if self.cfg.current_user_id in ids:
            self.account_var.set(self.cfg.current_user_id)
        elif ids:
            self.account_var.set(ids[0])
            self.cfg.current_user_id = ids[0]
            save_config(self.cfg)
        else:
            self.account_var.set("")

        current = self.cfg.get_current_account()
        if current:
            service = SERVICE_NAMES.get(current.service, current.service)
            self.current_account_var.set(f"{current.user_id}（{service}）")
        else:
            self.current_account_var.set("未添加账号")

        for row in self.accounts_tree.get_children():
            self.accounts_tree.delete(row)
        for uid in ids:
            raw = self.cfg.accounts.get(uid, {})
            service = SERVICE_NAMES.get(raw.get("service", "DX"), raw.get("service", "DX"))
            storage = raw.get("password_scheme") or ("旧版明文" if raw.get("password") else "缺失")
            label = f"{uid}（当前）" if uid == self.cfg.current_user_id else uid
            self.accounts_tree.insert(
                "",
                "end",
                iid=uid,
                values=(label, service, raw.get("host", DEFAULT_HOST), storage),
            )
        self.storage_var.set(config_path())

    def _on_account_selected(self, _event=None) -> None:
        self._switch_selected_account()

    def _switch_selected_account(self) -> None:
        uid = self.account_var.get().strip()
        if not uid:
            return
        if uid not in self.cfg.accounts:
            messagebox.showerror("账号不存在", "请选择有效账号。")
            return
        self.cfg.current_user_id = uid
        save_config(self.cfg)
        self._refresh_accounts()
        self._log("已切换当前账号。")

    def _selected_tree_user_id(self) -> str:
        selection = self.accounts_tree.selection()
        return selection[0] if selection else ""

    def _set_tree_current(self) -> None:
        uid = self._selected_tree_user_id()
        if not uid:
            messagebox.showinfo("请选择账号", "请先在账号列表中选择一个账号。")
            return
        self.account_var.set(uid)
        self._switch_selected_account()

    def _verify_tree_account(self) -> None:
        uid = self._selected_tree_user_id()
        if not uid:
            messagebox.showinfo("请选择账号", "请先在账号列表中选择一个账号。")
            return
        self._verify_account(uid)

    def _delete_tree_account(self) -> None:
        uid = self._selected_tree_user_id()
        if not uid:
            messagebox.showinfo("请选择账号", "请先在账号列表中选择一个账号。")
            return
        if not messagebox.askyesno("删除账号", f"确定删除账号 {uid} 吗？"):
            return
        self.cfg.remove_account(uid)
        save_config(self.cfg)
        self._refresh_accounts()
        self._log("已删除账号。")

    def _open_add_account(self) -> None:
        AddAccountDialog(self, self._save_new_account)

    def _save_new_account(self, account: AccountConfig, dialog: "AddAccountDialog") -> None:
        if self.worker_busy:
            messagebox.showinfo("请稍候", "已有任务正在运行。")
            return
        dialog.set_busy(True)
        self.worker_busy = True

        def work() -> None:
            try:
                self._put_log("正在验证账号…")
                result = login_plain(
                    account.user_id,
                    account.password,
                    account.service,
                    account.host,
                    max_session_attempts=1,
                    request_retries=2,
                )
                if not result.success:
                    self.events.put(("account_failed", (dialog, login_failure(result, action="账号验证"))))
                    return
                self.cfg.upsert_account(account)
                save_config(self.cfg)
                self.events.put(("account_saved", dialog))
            except Exception:
                self.events.put(("account_failed", (dialog, "验证或保存账号时出错，请检查设置后重试。")))
            finally:
                self.worker_busy = False

        threading.Thread(target=work, daemon=True).start()

    # ----- Actions -----

    def _maybe_autostart_watch(self) -> None:
        if not self.autostart_mode:
            return

        if not self.cfg.auto_auth:
            self._log("已随开机启动，自动守护当前未开启。")
            self.iconify()
            return

        account = self.cfg.get_current_account()
        if not account or not password_available(account):
            self.notebook.select(1)
            self.deiconify()
            self.lift()
            self._log("开机自动守护未开启，请先到“高级”页添加或更新账号。")
            return

        self._start_watch()
        self.iconify()

    def _initial_check(self) -> None:
        if not self.cfg.account_ids():
            self.status_var.set("状态: 未添加账号")
            self.notebook.select(1)
            if self.autostart_mode:
                self.deiconify()
                self.lift()
            return
        self._check_network_async()

    def _current_account(self) -> AccountConfig | None:
        account = self.cfg.get_current_account()
        if not account:
            messagebox.showinfo("没有账号", "请先添加账号。")
            return None
        if not password_available(account):
            messagebox.showerror("密码不可读取", "该账号密码不可读取，请重新添加账号。")
            return None
        return account

    def _check_network_async(self) -> None:
        if self._checking_network:
            return
        account = self.cfg.get_current_account()
        portal_host = account.host if account else DEFAULT_HOST
        timeout = float(self.timeout_var.get())
        self._checking_network = True
        self.check_button.configure(state="disabled", text="检测中…")

        def work() -> None:
            try:
                online = check_connectivity(timeout=timeout)
                report = None if online else collect_network_environment_report(portal_host=portal_host)
                self.events.put(("network", (online, report)))
            except Exception:
                self.events.put(("network_error", None))
            finally:
                self.events.put(("network_done", None))

        threading.Thread(target=work, daemon=True).start()

    def _verify_current(self) -> None:
        account = self._current_account()
        if account:
            self._verify_account(account.user_id)

    def _verify_account(self, user_id: str) -> None:
        account = self.cfg.get_account(user_id)
        if not account or not password_available(account):
            messagebox.showerror("账号不可用", "账号不存在或密码不可读取。")
            return
        self._run_login(account, label="测试登录")

    def _logout_current(self) -> None:
        account = self._current_account()
        if not account:
            return

        def work() -> None:
            self._put_log("正在注销下线…")
            result = logout_host(account.host)
            self.events.put(("logout", result))

        threading.Thread(target=work, daemon=True).start()

    def _run_login(self, account: AccountConfig, label: str = "登录") -> None:
        if self.worker_busy:
            messagebox.showinfo("请稍候", "已有任务正在运行。")
            return
        self.worker_busy = True

        def work() -> None:
            try:
                self._put_log("正在测试登录…")
                result = login_account(account, max_session_attempts=1, request_retries=2)
                self.events.put(("login", (label, result)))
            finally:
                self.worker_busy = False

        threading.Thread(target=work, daemon=True).start()

    def _start_watch(self) -> None:
        account = self._current_account()
        if not account:
            return
        if self.watch_thread and self.watch_thread.is_alive():
            return

        self.stop_event.clear()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status_var.set("状态: 守护中")
        self._log(f"已开始守护，每 {max(3, int(self.interval_var.get()))} 秒检查一次网络，断网会自动重连。")

        self.watch_thread = threading.Thread(target=self._watch_loop, daemon=True)
        self.watch_thread.start()

    def _stop_watch(self, *, reason: str = "") -> None:
        self.stop_event.set()
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self.status_var.set("状态: 已停止")
        self._log(reason or "已停止守护，断网后不再自动重连。")

    def _watch_loop(self) -> None:
        previous_failure = ""
        while not self.stop_event.is_set():
            account = self.cfg.get_current_account()
            if not account or not password_available(account):
                self.events.put(("watch_error", "当前账号无法读取，守护已停止，请到“高级”页重新添加账号。"))
                break

            online = check_connectivity(timeout=float(self.timeout_var.get()))
            if online:
                if previous_failure:
                    self.events.put(("watch_log", "网络已恢复正常，继续守护。"))
                previous_failure = ""
            else:
                if not previous_failure:
                    self.events.put(("watch_log", "检测到断网，正在尝试自动重连…"))
                result = login_account(account, max_session_attempts=1, request_retries=2)
                if not result.success and result.rejected:
                    self.events.put(("watch_error", login_failure(result, watching=True)))
                    break
                if result.success:
                    if wait_online(check_connectivity, float(self.timeout_var.get())):
                        self.events.put(("watch_log", "重连成功，网络已恢复。"))
                        failure = ""
                    else:
                        failure = "登录已通过，但外网还没放行，稍后会继续检查。"
                else:
                    failure = login_failure(result, watching=True)
                if failure and failure != previous_failure:
                    self.events.put(("watch_log", failure))
                previous_failure = failure

            self.events.put(("watch_status", not previous_failure))
            wait = max(3, int(self.interval_var.get()))
            for _ in range(wait):
                if self.stop_event.is_set():
                    break
                time.sleep(1)

        self.events.put(("watch_stopped", None))

    # ----- Settings -----

    def _refresh_startup_state(self) -> None:
        try:
            status = get_startup_status()
        except StartupError as exc:
            self.startup_var.set(False)
            self.startup_status_var.set(str(exc))
            return

        if not status.supported:
            self.startup_var.set(False)
            self.startup_status_var.set(status.reason)
            if hasattr(self, "startup_check"):
                self.startup_check.configure(state="disabled")
            return

        self.startup_var.set(status.enabled)
        self.cfg.auto_start = status.enabled
        save_config(self.cfg)
        if status.enabled:
            self.startup_status_var.set("已开启。下次开机会自动启动并按配置守护校园网。")
        else:
            self.startup_status_var.set("未开启。需要时可勾选开机自动守护。")

    def _toggle_auto_auth(self) -> None:
        self.cfg.auto_auth = bool(self.auto_auth_var.get())
        save_config(self.cfg)
        if self.cfg.auto_auth:
            self._log("已开启：程序启动后自动开始守护。")
        else:
            self._log("已关闭：程序启动后不自动开始守护。")

    def _toggle_startup(self) -> None:
        enable = bool(self.startup_var.get())
        try:
            if enable:
                enable_startup(mode="gui")
                self.cfg.auto_start = True
                self.cfg.auto_auth = True
                self.auto_auth_var.set(True)
                save_config(self.cfg)
                self.startup_status_var.set("已开启。下次开机会自动启动并按配置守护校园网。")
                self._log("开机自动守护已开启。")
            else:
                disable_startup()
                self.cfg.auto_start = False
                save_config(self.cfg)
                self.startup_status_var.set("未开启。需要时可勾选开机自动守护。")
                self._log("开机自动守护已关闭。")
        except StartupError as exc:
            self.startup_var.set(not enable)
            messagebox.showerror("开机自启动设置失败", str(exc))
            self._refresh_startup_state()

    def _choose_storage(self) -> None:
        directory = filedialog.askdirectory(title="选择账号配置保存文件夹")
        if not directory:
            return
        try:
            path = set_config_path(directory)
            self.storage_var.set(str(path))
            self.cfg = load_config()
            self._refresh_accounts()
            self._log("账号配置保存位置已更新。")
            messagebox.showinfo("保存位置已设置", f"账号配置将保存到:\n{path}")
        except Exception as exc:
            messagebox.showerror("设置失败", str(exc))

    def _reset_storage(self) -> None:
        path = reset_config_path()
        self.storage_var.set(str(path))
        self.cfg = load_config()
        self._refresh_accounts()
        self._log("已恢复默认保存位置。")

    # ----- Event/log -----

    def _put_log(self, message: str) -> None:
        self.events.put(("log", message))

    def _log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{ts}] {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _drain_events(self) -> None:
        try:
            while True:
                event, payload = self.events.get_nowait()
                if event == "log":
                    self._log(str(payload))
                elif event == "network_done":
                    self._checking_network = False
                    self.check_button.configure(state="normal", text="检测网络")
                elif event == "network_error":
                    self._log("网络检测未完成，请稍后再试。")
                elif event == "network":
                    if isinstance(payload, tuple):
                        online, report = payload
                    else:
                        online, report = bool(payload), None
                    state = "外网已连通" if online else "外网未连通"
                    self.status_var.set(f"{state}（{datetime.now():%H:%M:%S}）")
                    lines = network_messages(online, report)
                    if lines != getattr(self, "_last_network_lines", ()):
                        for line in lines:
                            self._log(line)
                        self._last_network_lines = lines
                elif event == "login":
                    label, result = payload
                    self._last_network_lines = ()
                    if result.success:
                        self.status_var.set(f"状态: {label}成功")
                        self._log(f"{label}成功。")
                    else:
                        self.status_var.set(f"状态: {label}失败")
                        self._log(login_failure(result, action=label))
                elif event == "logout":
                    self._last_network_lines = ()
                    result = payload
                    if result.success:
                        self._log("已注销下线。")
                        self.status_var.set("状态: 已注销")
                    else:
                        self._log("暂时无法确认是否已下线，请检查校园网连接。")
                elif event == "watch_status":
                    if not self.stop_event.is_set():
                        state = "网络正常" if payload else "等待重连"
                        self.status_var.set(f"守护中，{state}（{datetime.now():%H:%M:%S}）")
                elif event == "watch_log":
                    self._last_network_lines = ()
                    self._log(str(payload))
                elif event == "watch_error":
                    self._stop_watch(reason=str(payload))
                elif event == "watch_stopped":
                    self.start_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                elif event == "account_saved":
                    dialog = payload
                    dialog.destroy()
                    self.cfg = load_config()
                    self._refresh_accounts()
                    self._log("账号验证通过，已保存。")
                    self.notebook.select(0)
                elif event == "account_failed":
                    dialog, error = payload
                    dialog.set_busy(False)
                    messagebox.showerror("账号验证失败", str(error))
                    self._log(str(error))
        except queue.Empty:
            pass
        self.after(200, self._drain_events)


class AddAccountDialog(tk.Toplevel):
    def __init__(self, parent: CyberLobsterGUI, on_save) -> None:
        super().__init__(parent)
        self.title("添加账号")
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.on_save = on_save

        self.service_var = tk.StringVar(value="电信")
        self.user_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.host_var = tk.StringVar(value=DEFAULT_HOST)
        self.save_button: ttk.Button | None = None

        self._build()
        self.user_entry.focus_set()

    def _build(self) -> None:
        frame = ttk.Frame(self, padding=16)
        frame.grid(row=0, column=0, sticky="nsew")

        ttk.Label(frame, text="运营商").grid(row=0, column=0, sticky="w", pady=6)
        ttk.Combobox(
            frame,
            textvariable=self.service_var,
            values=list(SERVICE_VALUES.keys()),
            state="readonly",
            width=24,
        ).grid(row=0, column=1, sticky="ew", pady=6)

        ttk.Label(frame, text="学号").grid(row=1, column=0, sticky="w", pady=6)
        self.user_entry = ttk.Entry(frame, textvariable=self.user_var, width=28)
        self.user_entry.grid(row=1, column=1, sticky="ew", pady=6)

        ttk.Label(frame, text="密码").grid(row=2, column=0, sticky="w", pady=6)
        ttk.Entry(frame, textvariable=self.password_var, show="*", width=28).grid(row=2, column=1, sticky="ew", pady=6)

        ttk.Label(frame, text="认证服务器").grid(row=3, column=0, sticky="w", pady=6)
        ttk.Entry(frame, textvariable=self.host_var, width=28).grid(row=3, column=1, sticky="ew", pady=6)

        note = "保存前会先验证登录；密码不会明文保存。"
        ttk.Label(frame, text=note, wraplength=280).grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 12))

        buttons = ttk.Frame(frame)
        buttons.grid(row=5, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="right")
        self.save_button = ttk.Button(buttons, text="保存并验证", command=self._save)
        self.save_button.pack(side="right", padx=(0, 8))

    def _save(self) -> None:
        user_id = self.user_var.get().strip()
        password = self.password_var.get()
        host = self.host_var.get().strip() or DEFAULT_HOST
        service = SERVICE_VALUES.get(self.service_var.get(), "DX")

        if not user_id:
            messagebox.showinfo("缺少学号", "请输入学号。")
            return
        if not password:
            messagebox.showinfo("缺少密码", "请输入密码。")
            return

        account = AccountConfig(user_id=user_id, password=password, service=service, host=host)
        self.on_save(account, self)

    def set_busy(self, busy: bool) -> None:
        if self.save_button:
            self.save_button.configure(state="disabled" if busy else "normal")


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--autostart", action="store_true")
    args, _unknown = parser.parse_known_args()
    app = CyberLobsterGUI(autostart=args.autostart)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
