"""Native Windows desktop UI for the autonomous Band Uprising card counter."""
from __future__ import annotations

import ctypes
import os
import queue
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter import font as tkfont

from .capture import (
    APP_TITLE,
    CaptureWindow,
    list_capture_windows,
)
from .overlay import CompactOverlay
from .tracker import SEAT_LABELS, TrackerSnapshot, counts_text
from .worker import MonitorWorker

NAMES = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2", "小王", "大王")
RANK_TOTALS = {name: (1 if name in ("小王", "大王") else 4) for name in NAMES}

BG = "#0b0f0c"
PANEL = "#151c16"
PANEL_2 = "#101611"
TILE = "#1a241c"
TILE_ZERO = "#111711"
TILE_SUMMARY = "#111a13"
BORDER = "#2a362d"
BORDER_SOFT = "#202a22"
TEXT = "#eef2e7"
TEXT_SOFT = "#b9c3b5"
MUTED = "#879584"
FAINT = "#5e6c60"
LIME = "#ccf25c"
LIME_DARK = "#162008"
AMBER = "#ffb452"
CYAN = "#78d2ff"
APRICOT = "#ffb16e"
ROSE = "#ff887b"
SEAT_COLORS = (LIME, CYAN, APRICOT)


class AutoCounterApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.closing = False
        self.scale = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
        self.families = set(tkfont.families(root))
        self.f_ui_family = "Microsoft YaHei UI" if "Microsoft YaHei UI" in self.families else "Microsoft YaHei"
        self.f_display_family = "Bahnschrift" if "Bahnschrift" in self.families else "Segoe UI"
        self.f_mono_family = (
            "Cascadia Mono"
            if "Cascadia Mono" in self.families
            else "Consolas"
            if "Consolas" in self.families
            else "Courier New"
        )

        self.width = self.px(1090)
        self.height = self.px(832)
        self.output: queue.Queue = queue.Queue(maxsize=64)
        self.worker: MonitorWorker | None = None
        self.worker_alive = False
        self.paused = False
        self.no_table = True
        self.start_banner = False
        self.status_message = "正在启动屏幕监测…"
        self.error_message = ""
        self.target: dict | None = None
        self.read_ms = 0.0
        self.snapshot = TrackerSnapshot()
        self._last_history_sig = None
        self._poll_after_id = None
        self._source_dialog: tk.Toplevel | None = None
        self._status_visual = ("● 正在启动", "#172213", LIME)

        root.title(APP_TITLE)
        root.configure(bg=BG)
        icon_path = Path(__file__).resolve().parents[1] / "assets" / "app_icon.png"
        if icon_path.exists():
            try:
                self._icon = tk.PhotoImage(file=str(icon_path))
                root.iconphoto(True, self._icon)
            except Exception:
                self._icon = None
        root.minsize(self.px(930), self.px(680))
        self._place_window()
        self._build_styles()
        self._build_ui()
        self.overlay = CompactOverlay(
            self.root,
            self.f_ui_family,
            self.f_display_family,
            on_hide=self._overlay_hidden,
            state_path=self._overlay_state_path(),
            on_position_changed=self._refresh_overlay,
        )

        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<F7>", lambda _event: self.toggle_overlay())
        root.bind("<F8>", lambda _event: self.toggle_pause())
        root.bind("<F9>", lambda _event: self.reset_deal())
        root.bind("<F10>", lambda _event: self.open_source_dialog())
        root.update_idletasks()
        self.exclude_hwnd = self._root_hwnd()
        self._start_worker()
        self._apply_snapshot()
        self._update_status()
        root.after(80, self._poll_events)

    # ------------------------------------------------------------------ layout
    def px(self, value: float) -> int:
        return max(1, int(round(value * self.scale)))

    def _place_window(self) -> None:
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = max(self.px(8), screen_w - self.width - self.px(34))
        y = max(self.px(12), self.px(42))
        if y + self.height > screen_h - self.px(24):
            y = max(self.px(8), (screen_h - self.height) // 2)
        self.root.geometry(f"{self.width}x{self.height}+{x}+{y}")

    def _root_hwnd(self) -> int:
        try:
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p
            handle = user32.GetAncestor(int(self.root.winfo_id()), 2)
            return int(handle or self.root.winfo_id())
        except Exception:
            return int(self.root.winfo_id())

    def _font(self, kind: str, size: int, bold: bool = False) -> tuple:
        family = {
            "ui": self.f_ui_family,
            "display": self.f_display_family,
            "mono": self.f_mono_family,
        }[kind]
        return (family, size, "bold") if bold else (family, size)

    def _build_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Ledger.Treeview",
            background=PANEL_2,
            fieldbackground=PANEL_2,
            foreground=TEXT_SOFT,
            borderwidth=0,
            relief="flat",
            rowheight=self.px(27),
            font=self._font("ui", 9),
        )
        style.configure(
            "Ledger.Treeview.Heading",
            background="#1d281f",
            foreground=MUTED,
            borderwidth=0,
            relief="flat",
            padding=(self.px(7), self.px(5)),
            font=self._font("ui", 8, True),
        )
        style.map(
            "Ledger.Treeview",
            background=[("selected", "#29371f")],
            foreground=[("selected", TEXT)],
        )
        style.map("Ledger.Treeview.Heading", background=[("active", "#263424")])
        style.layout("Ledger.Treeview", [("Ledger.Treeview.treearea", {"sticky": "nswe"})])

    def _label(self, parent, text="", *, fg=TEXT, bg=PANEL, font=None, **kwargs):
        return tk.Label(
            parent,
            text=text,
            fg=fg,
            bg=bg,
            font=font or self._font("ui", 10),
            **kwargs,
        )

    def _button(self, parent, text, command, *, primary=False, small=False):
        bg = LIME if primary else PANEL_2
        fg = LIME_DARK if primary else TEXT_SOFT
        active_bg = "#e0ff86" if primary else "#202c22"
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=LIME_DARK if primary else TEXT,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=LIME if primary else BORDER,
            highlightcolor=LIME if primary else MUTED,
            padx=self.px(10) if small else self.px(12),
            pady=self.px(4) if small else self.px(6),
            font=self._font("ui", 9, True),
            cursor="hand2",
            takefocus=False,
        )

    def _build_ui(self) -> None:
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True, padx=self.px(18), pady=(self.px(11), self.px(8)))
        self.main_frame = main

        # --- header -----------------------------------------------------------
        header = tk.Frame(main, bg=BG)
        header.pack(fill="x")
        left = tk.Frame(header, bg=BG)
        left.pack(side="left", anchor="w")
        self._label(
            left,
            "环带斗牌 · 自动记牌器",
            bg=BG,
            font=self._font("ui", 18, True),
        ).pack(anchor="w")
        self._label(
            left,
            "只读屏幕  ·  不读内存  ·  不操作游戏    ｜    出牌顺序：我 → 左家 → 右家",
            bg=BG,
            fg=MUTED,
            font=self._font("ui", 9),
        ).pack(anchor="w", pady=(self.px(1), 0))

        controls = tk.Frame(header, bg=BG)
        controls.pack(side="right", anchor="e")
        self.status_pill = tk.Label(
            controls,
            text="● 正在启动",
            bg="#172213",
            fg=LIME,
            font=self._font("ui", 9, True),
            padx=self.px(10),
            pady=self.px(6),
        )
        self.status_pill.pack(side="left", padx=(0, self.px(6)))
        self.pause_button = self._button(controls, "暂停", self.toggle_pause, small=True)
        self.pause_button.pack(side="left", padx=self.px(3))
        self.reset_button = self._button(controls, "重置本局", self.reset_deal, small=True)
        self.reset_button.pack(side="left", padx=self.px(3))
        self.source_button = self._button(controls, "选择窗口", self.open_source_dialog, small=True)
        self.source_button.pack(side="left", padx=self.px(3))
        self.overlay_button = self._button(controls, "显示悬浮", self.toggle_overlay, small=True)
        self.overlay_button.pack(side="left", padx=self.px(3))

        # --- four summary cards ----------------------------------------------
        stats = tk.Frame(main, bg=BG)
        stats.pack(fill="x", pady=(self.px(9), self.px(8)))
        for col in range(4):
            stats.grid_columnconfigure(col, weight=1, uniform="stat")
        self.identity_value = self._make_stat(stats, 0, "我的身份", "地主 / 农民", "—", unit="", fg=LIME)
        self.outside_value = self._make_stat(stats, 1, "外面还有", "左家 + 右家尚未打出", "—", fg=LIME)
        self.own_value = self._make_stat(stats, 2, "我的手牌", "随出牌自动减少", "—", fg=TEXT)
        self.played_value = self._make_stat(stats, 3, "累计已出", "三家已打出合计", "—", fg=TEXT)

        # --- my hand and bottom cards ----------------------------------------
        hand_panel = tk.Frame(
            main, bg=PANEL, highlightbackground=BORDER, highlightthickness=1
        )
        hand_panel.pack(fill="x", pady=(0, self.px(8)))
        hand_inner = tk.Frame(hand_panel, bg=PANEL)
        hand_inner.pack(fill="x", padx=self.px(14), pady=self.px(8))
        hand_left = tk.Frame(hand_inner, bg=PANEL)
        hand_left.pack(side="left", fill="x", expand=True)
        self.hand_title = self._label(
            hand_left, "我的手牌  ·  等待识别", bg=PANEL, fg=TEXT_SOFT, font=self._font("ui", 9, True)
        )
        self.hand_title.pack(anchor="w")
        self.hand_text = self._label(
            hand_left,
            "从发牌开始监测后，这里会显示你持有的牌。",
            bg=PANEL,
            fg=MUTED,
            font=self._font("mono", 10),
            anchor="w",
            justify="left",
            wraplength=self.px(670),
        )
        self.hand_text.pack(anchor="w", pady=(self.px(2), 0))
        bottom_box = tk.Frame(hand_inner, bg=PANEL)
        bottom_box.pack(side="right", anchor="ne", padx=(self.px(12), 0))
        self._label(bottom_box, "底牌  BOTTOM", bg=PANEL, fg=MUTED, font=self._font("ui", 8)).pack(anchor="e")
        self.bottom_label = self._label(
            bottom_box,
            "未翻开",
            bg=PANEL,
            fg=AMBER,
            font=self._font("display", 14, True),
        )
        self.bottom_label.pack(anchor="e", pady=(self.px(4), 0))

        # --- remaining pool ---------------------------------------------------
        pool = tk.Frame(main, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        pool.pack(fill="x")
        pool_head = tk.Frame(pool, bg=PANEL)
        pool_head.pack(fill="x", padx=self.px(14), pady=(self.px(10), self.px(5)))
        self._label(pool_head, "余牌池", bg=PANEL, font=self._font("ui", 14, True)).pack(side="left")
        self._label(
            pool_head,
            "外面还剩的牌，底牌只做标记、不重复扣牌",
            bg=PANEL,
            fg=MUTED,
            font=self._font("ui", 9),
        ).pack(side="left", padx=(self.px(10), 0), pady=(self.px(4), 0))
        legend = tk.Frame(pool_head, bg=PANEL)
        legend.pack(side="right")
        self._label(legend, "◆ 底牌标记", bg=PANEL, fg=AMBER, font=self._font("ui", 8, True)).pack(
            side="left", padx=(0, self.px(10))
        )
        self._label(legend, "绝张", bg=PANEL, fg=ROSE, font=self._font("ui", 8, True)).pack(side="left")

        self.pool_grid = tk.Frame(pool, bg=PANEL)
        self.pool_grid.pack(fill="x", padx=self.px(11), pady=(0, self.px(6)))
        for col in range(8):
            self.pool_grid.grid_columnconfigure(col, weight=1, uniform="pool")
        self.tiles: dict[str, dict] = {}
        for index, name in enumerate(NAMES):
            self.tiles[name] = self._make_tile(index, name)
        self.summary_tile = self._make_summary_tile(index=15)
        self.pool_footer = self._label(
            pool,
            "数字 = 54 − 我的起手手牌 − 左家已出 − 右家已出　·　「在手」为当前手牌，「已出」为三家累计已出。",
            bg=PANEL,
            fg=MUTED,
            font=self._font("ui", 8),
        )
        self.pool_footer.pack(anchor="w", padx=self.px(14), pady=(0, self.px(8)))

        # --- recent plays + history ------------------------------------------
        bottom_row = tk.Frame(main, bg=BG)
        bottom_row.pack(fill="both", expand=True, pady=(self.px(9), self.px(5)))
        bottom_row.grid_columnconfigure(0, weight=5)
        bottom_row.grid_columnconfigure(1, weight=6)
        bottom_row.grid_rowconfigure(0, weight=1)

        recent = tk.Frame(bottom_row, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        recent.grid(row=0, column=0, sticky="nsew", padx=(0, self.px(7)))
        recent_head = tk.Frame(recent, bg=PANEL)
        recent_head.pack(fill="x", padx=self.px(12), pady=(self.px(8), self.px(4)))
        self._label(recent_head, "各家最近出牌", bg=PANEL, font=self._font("ui", 11, True)).pack(side="left")
        self._label(
            recent_head, "来自记牌本（含不出）", bg=PANEL, fg=MUTED, font=self._font("ui", 8)
        ).pack(side="right", pady=(self.px(3), 0))
        seat_row = tk.Frame(recent, bg=PANEL)
        seat_row.pack(fill="both", expand=True, padx=self.px(9), pady=(0, self.px(8)))
        for col in range(3):
            seat_row.grid_columnconfigure(col, weight=1, uniform="seat")
        self.recent_widgets = []
        for seat in range(3):
            box = tk.Frame(
                seat_row,
                bg=PANEL_2,
                highlightbackground=BORDER_SOFT,
                highlightthickness=1,
                padx=self.px(8),
                pady=self.px(6),
            )
            box.grid(row=0, column=seat, sticky="nsew", padx=(0 if seat == 0 else self.px(4), 0))
            top = tk.Frame(box, bg=PANEL_2)
            top.pack(fill="x")
            name_label = self._label(top, SEAT_LABELS[seat], bg=PANEL_2, fg=SEAT_COLORS[seat], font=self._font("ui", 10, True))
            name_label.pack(side="left")
            role_label = self._label(top, "", bg=PANEL_2, fg=MUTED, font=self._font("ui", 8))
            role_label.pack(side="left", padx=(self.px(4), 0), pady=(self.px(2), 0))
            turn_label = self._label(top, "", bg=PANEL_2, fg=SEAT_COLORS[seat], font=self._font("ui", 8, True))
            turn_label.pack(side="right", pady=(self.px(2), 0))
            cards_label = self._label(
                box,
                "—",
                bg=PANEL_2,
                fg=TEXT_SOFT,
                font=self._font("display", 11, True),
                anchor="w",
                justify="left",
                wraplength=self.px(160),
            )
            cards_label.pack(fill="x", anchor="w", pady=(self.px(3), 0))
            self.recent_widgets.append(
                {"box": box, "role": role_label, "turn": turn_label, "cards": cards_label}
            )

        history = tk.Frame(bottom_row, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        history.grid(row=0, column=1, sticky="nsew", padx=(self.px(7), 0))
        hist_head = tk.Frame(history, bg=PANEL)
        hist_head.pack(fill="x", padx=self.px(11), pady=(self.px(8), self.px(3)))
        self._label(hist_head, "出牌记录", bg=PANEL, font=self._font("ui", 11, True)).pack(side="left")
        self.history_count_label = self._label(hist_head, "0 手  ·  最新在上", bg=PANEL, fg=MUTED, font=self._font("ui", 8))
        self.history_count_label.pack(side="right", pady=(self.px(3), 0))
        self.history_tree = ttk.Treeview(
            history,
            columns=("no", "seat", "cards"),
            show="headings",
            height=5,
            style="Ledger.Treeview",
            selectmode="none",
        )
        self.history_tree.heading("no", text="序号")
        self.history_tree.heading("seat", text="出牌方")
        self.history_tree.heading("cards", text="牌面")
        self.history_tree.column("no", width=self.px(44), minwidth=self.px(38), anchor="center", stretch=False)
        self.history_tree.column("seat", width=self.px(64), minwidth=self.px(54), anchor="center", stretch=False)
        self.history_tree.column("cards", width=self.px(280), minwidth=self.px(120), anchor="w", stretch=True)
        self.history_tree.tag_configure("latest", background="#1d2b1e", foreground=TEXT)
        self.history_tree.tag_configure("normal", background=PANEL_2, foreground=TEXT_SOFT)
        self.history_tree.tag_configure("pass", background=PANEL_2, foreground=FAINT)
        self.history_tree.tag_configure("guessed", background="#2b2515", foreground=AMBER)
        self.history_tree.pack(fill="both", expand=True, padx=self.px(7), pady=(0, self.px(7)))
        self.history_placeholder = self._label(
            history,
            "等待完整开局后开始记录",
            bg=PANEL_2,
            fg=FAINT,
            font=self._font("ui", 9),
        )
        self.history_placeholder.place(relx=0.52, rely=0.68, anchor="center")

        # --- status line ------------------------------------------------------
        status = tk.Frame(main, bg=BG)
        status.pack(fill="x")
        self.source_label = self._label(
            status, "正在启动屏幕监测…", bg=BG, fg=MUTED, font=self._font("ui", 8)
        )
        self.source_label.pack(anchor="w")
        self.detail_label = self._label(
            status,
            "保持环带斗牌窗口完整可见；本软件不会阻止系统录屏，也不会点击或修改游戏。",
            bg=BG,
            fg=FAINT,
            font=self._font("ui", 8),
        )
        self.detail_label.pack(anchor="w", pady=(self.px(1), 0))

    def _make_stat(self, parent, col: int, title: str, footer: str, value: str, *, unit: str = "张", fg: str = TEXT):
        card = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else self.px(5), 0))
        card.grid_columnconfigure(0, weight=1)
        self._label(card, title, bg=PANEL, fg=MUTED, font=self._font("ui", 9)).grid(
            row=0, column=0, sticky="w", padx=self.px(13), pady=(self.px(8), 0)
        )
        row = tk.Frame(card, bg=PANEL)
        row.grid(row=1, column=0, sticky="w", padx=self.px(13), pady=(self.px(1), 0))
        value_label = self._label(row, value, bg=PANEL, fg=fg, font=self._font("display", 26, True))
        value_label.pack(side="left")
        if unit:
            self._label(row, unit, bg=PANEL, fg=MUTED, font=self._font("ui", 9)).pack(
                side="left", padx=(self.px(4), 0), pady=(self.px(10), 0)
            )
        footer_label = self._label(card, footer, bg=PANEL, fg=FAINT, font=self._font("ui", 8))
        footer_label.grid(
            row=2, column=0, sticky="w", padx=self.px(13), pady=(0, self.px(8))
        )
        if col == 0:
            self.identity_hint = footer_label
        return value_label

    def _make_tile(self, index: int, name: str) -> dict:
        tile = tk.Frame(
            self.pool_grid,
            bg=TILE,
            highlightbackground=BORDER,
            highlightthickness=1,
            height=self.px(99),
            cursor="hand2",
        )
        tile.grid(row=index // 8, column=index % 8, sticky="nsew", padx=self.px(4), pady=self.px(4))
        tile.grid_propagate(False)
        rank_fg = CYAN if name == "小王" else AMBER if name == "大王" else TEXT
        rank_label = self._label(
            tile,
            name,
            bg=TILE,
            fg=rank_fg,
            font=self._font("display", 17 if len(name) == 1 else 13, True),
        )
        rank_label.place(x=self.px(10), y=self.px(6))
        badge = self._label(tile, "", bg=TILE, fg=AMBER, font=self._font("ui", 8, True))
        badge.place(relx=1.0, x=-self.px(8), y=self.px(9), anchor="ne")
        number_row = tk.Frame(tile, bg=TILE)
        number_row.place(x=self.px(10), y=self.px(30))
        number = self._label(number_row, "—", bg=TILE, fg=TEXT, font=self._font("display", 27, True))
        number.pack(side="left")
        unit = self._label(number_row, "张", bg=TILE, fg=MUTED, font=self._font("ui", 9))
        unit.pack(side="left", padx=(self.px(3), 0), pady=(self.px(10), 0))
        foot = self._label(tile, "等待开局", bg=TILE, fg=MUTED, font=self._font("ui", 8))
        foot.place(x=self.px(10), y=self.px(76))
        return {
            "frame": tile,
            "rank": rank_label,
            "badge": badge,
            "number_row": number_row,
            "number": number,
            "unit": unit,
            "foot": foot,
            "rank_fg": rank_fg,
            "name": name,
        }

    def _make_summary_tile(self, index: int) -> dict:
        tile = tk.Frame(
            self.pool_grid,
            bg=TILE_SUMMARY,
            highlightbackground=BORDER_SOFT,
            highlightthickness=1,
            height=self.px(99),
        )
        tile.grid(row=index // 8, column=index % 8, sticky="nsew", padx=self.px(4), pady=self.px(4))
        tile.grid_propagate(False)
        head = self._label(tile, "本局已记", bg=TILE_SUMMARY, fg=MUTED, font=self._font("ui", 8))
        head.place(x=self.px(10), y=self.px(8))
        number_row = tk.Frame(tile, bg=TILE_SUMMARY)
        number_row.place(x=self.px(10), y=self.px(30))
        number = self._label(number_row, "—", bg=TILE_SUMMARY, fg=LIME, font=self._font("display", 24, True))
        number.pack(side="left")
        unit = self._label(number_row, "手", bg=TILE_SUMMARY, fg=MUTED, font=self._font("ui", 9))
        unit.pack(side="left", padx=(self.px(3), 0), pady=(self.px(8), 0))
        foot = self._label(tile, "等待开局", bg=TILE_SUMMARY, fg=MUTED, font=self._font("ui", 8))
        foot.place(x=self.px(10), y=self.px(76))
        return {"frame": tile, "number": number, "foot": foot, "head": head}

    # --------------------------------------------------------------- worker
    def _start_worker(self, pinned_hwnd: int | None = None) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.worker.stop()
        # Drain stale events so an old worker cannot overwrite the new one.
        while True:
            try:
                self.output.get_nowait()
            except queue.Empty:
                break
        self.worker = MonitorWorker(
            self.output,
            exclude_hwnd=self.exclude_hwnd,
            pinned_hwnd=pinned_hwnd,
            interval=0.45,
        )
        self.worker_alive = True
        self.worker.start()
        self.no_table = True
        self.start_banner = False
        self.error_message = ""
        self.status_message = "正在加载本地识别模型…"
        self.target = None

    def _poll_events(self) -> None:
        if self.closing:
            return
        changed = False
        while True:
            try:
                event = self.output.get_nowait()
            except queue.Empty:
                break
            kind = event.get("type")
            if kind == "frame":
                self.snapshot = event["snapshot"]
                self.target = event["target"]
                self.read_ms = float(event.get("read_ms", 0.0))
                self.no_table = False
                self.start_banner = False
                self.error_message = ""
                self.status_message = ""
                changed = True
            elif kind == "start_banner":
                self.start_banner = True
                self.no_table = True
                self.target = event.get("target")
                self.status_message = event.get("message", "已检测到「对局开始」横幅")
                self.error_message = ""
                changed = True
            elif kind == "no_table":
                self.no_table = True
                self.start_banner = False
                self.status_message = event.get("message", "没有检测到牌桌")
                changed = True
            elif kind == "status":
                self.status_message = event.get("message", "")
                changed = True
            elif kind == "reset":
                self.snapshot = TrackerSnapshot()
                self.status_message = event.get("message", "")
                self.no_table = True
                self.start_banner = False
                self.target = None
                changed = True
            elif kind == "error":
                self.error_message = event.get("message", "识别异常")
                self.worker_alive = False
                changed = True
        if self.worker is not None and not self.worker.is_alive():
            self.worker_alive = False
        if changed:
            self._apply_snapshot()
            self._update_status()
        self._poll_after_id = self.root.after(80, self._poll_events)

    def _apply_snapshot(self) -> None:
        s = self.snapshot
        ready = s.book_ready
        has_landlord = s.landlord is not None

        # Summary cards
        self.identity_value.configure(text=s.my_role_label if has_landlord else "—")
        self.identity_value.configure(fg=LIME if s.my_role == 0 else AMBER if s.my_role == 1 else TEXT)
        if has_landlord:
            self.identity_hint.configure(
                text=f"地主：{s.landlord_label}  ·  出牌顺序：我 → 左家 → 右家"
            )
        else:
            self.identity_hint.configure(text="地主 / 农民")
        self.outside_value.configure(text=str(s.outside_total) if ready else "—")
        self.own_value.configure(text=str(s.hand_count) if (ready or s.hand) else "—")
        self.played_value.configure(text=str(s.played_total) if ready else "—")

        # Hand and bottom cards
        if s.hand and (ready or s.hand_count):
            hand_values = tuple(s.hand.get(name, 0) for name in NAMES)
            self.hand_text.configure(
                text=counts_text(hand_values, "—"),
                fg=TEXT if ready else TEXT_SOFT,
            )
            self.hand_title.configure(text=f"我的手牌  ·  {s.hand_count} 张", fg=TEXT_SOFT)
        elif ready:
            self.hand_text.configure(text="手牌已出完", fg=TEXT_SOFT)
            self.hand_title.configure(text="我的手牌  ·  0 张", fg=TEXT_SOFT)
        else:
            self.hand_text.configure(
                text="从发牌开始监测后，这里会显示你持有的牌。", fg=MUTED
            )
            self.hand_title.configure(text="我的手牌  ·  等待识别", fg=TEXT_SOFT)
        bottom_values = tuple(s.bottom.get(name, 0) for name in NAMES)
        self.bottom_label.configure(
            text=counts_text(bottom_values, "未翻开") if s.bottom_total else "未翻开",
            fg=AMBER if s.bottom_total else FAINT,
        )

        # Remaining tiles
        for name in NAMES:
            tile = self.tiles[name]
            remaining = s.outside.get(name, 0) if ready else None
            own = s.hand.get(name, 0) if ready else 0
            played = s.played.get(name, 0) if ready else 0
            bottom = s.bottom.get(name, 0) if s.bottom_total else 0
            zero = remaining == 0
            bg = TILE_ZERO if zero else TILE
            border = "#313d33" if not zero else "#2a302b"
            tile["frame"].configure(bg=bg, highlightbackground=border)
            tile["rank"].configure(bg=bg, fg=FAINT if zero else tile["rank_fg"])
            tile["number_row"].configure(bg=bg)
            tile["number"].configure(bg=bg, fg=FAINT if zero else TEXT, text="—" if remaining is None else str(remaining))
            tile["unit"].configure(bg=bg, fg=FAINT if zero else MUTED)
            tile["foot"].configure(bg=bg, fg=FAINT if zero else MUTED)
            if remaining is None:
                tile["foot"].configure(text=f"共 {RANK_TOTALS[name]} 张")
                tile["badge"].configure(text="", bg=bg)
            else:
                tile["foot"].configure(text=f"在手 {own}  ·  已出 {played}")
                if zero and bottom:
                    badge_text, badge_fg = f"◆底{bottom} · 绝张", ROSE
                elif zero:
                    badge_text, badge_fg = "绝张", ROSE
                elif bottom:
                    badge_text, badge_fg = f"◆ 底牌 {bottom}", AMBER
                else:
                    badge_text, badge_fg = "", AMBER
                tile["badge"].configure(text=badge_text, fg=badge_fg, bg=bg)

        self.summary_tile["number"].configure(text=str(s.history_len) if ready else "—")
        self.summary_tile["foot"].configure(
            text=f"{s.played_total} 张已出" if ready else "等待开局"
        )

        # Recent play boxes
        for seat in range(3):
            widgets = self.recent_widgets[seat]
            role = s.roles[seat] if has_landlord else ""
            widgets["role"].configure(
                text=role,
                fg=LIME if role == "地主" else AMBER if role == "农民" else MUTED,
            )
            widgets["turn"].configure(
                text="● 行动中" if (ready and s.turn == seat and s.stage == "playing") else ""
            )
            recent = s.last_plays[seat] if has_landlord else {"kind": "none", "text": "—"}
            text = recent.get("text", "—")
            fg = MUTED if recent.get("kind") == "pass" else TEXT_SOFT if recent.get("kind") == "none" else TEXT
            widgets["cards"].configure(text=text, fg=fg)

        # History table: rebuild only on change
        history = list(s.history) if ready else []
        self.history_count_label.configure(text=f"{len(history)} 手  ·  最新在上")
        signature = tuple(
            (item["index"], item["seat"], item["text"], bool(item.get("guessed"))) for item in history
        )
        if signature != self._last_history_sig:
            self._last_history_sig = signature
            tree = self.history_tree
            for item_id in tree.get_children():
                tree.delete(item_id)
            total = len(history)
            for item in reversed(history):
                tag = "guessed" if item.get("guessed") else "pass" if item.get("pass") else "latest" if item["index"] == total else "normal"
                tree.insert(
                    "",
                    "end",
                    values=(f'{item["index"]:02d}', item["seat_label"], item["text"]),
                    tags=(tag,),
                )
            self._history_sig = signature
        if history:
            self.history_placeholder.place_forget()
        else:
            self.history_placeholder.configure(
                text="等待自动记录第一手…" if ready else "等待完整开局后开始记录"
            )
            self.history_placeholder.place(relx=0.52, rely=0.68, anchor="center")
            self.history_placeholder.lift()

        # Window title gives a useful taskbar summary.
        if ready:
            self.root.title(f"{s.headline} · {s.my_role_label} · 外面 {s.outside_total} 张 — {APP_TITLE}")
        else:
            self.root.title(APP_TITLE)

    def _update_status(self) -> None:
        s = self.snapshot
        if not self.worker_alive:
            if self.error_message:
                text, bg, fg = "● 识别异常", "#341918", ROSE
            else:
                text, bg, fg = "● 已停止", "#2b1a18", ROSE
        elif self.paused:
            text, bg, fg = "● 已暂停", "#2e2615", AMBER
        elif self.start_banner:
            text, bg, fg = "● 对局开始", "#172213", LIME
        elif self.no_table:
            text, bg, fg = "● 等待牌桌", "#17242a", CYAN
        elif s.stage == "playing":
            text, bg, fg = "● 自动记牌中", "#172213", LIME
        elif s.stage == "bidding":
            text, bg, fg = "● 抢地主阶段", "#17242a", CYAN
        elif s.stage == "starting":
            text, bg, fg = "● 等待完整开局", "#2e2615", AMBER
        elif s.stage == "finished":
            text, bg, fg = "● 本局结束", "#172213", LIME
        else:
            text, bg, fg = "● 准备中", "#1b231c", MUTED
        self.status_pill.configure(text=text, bg=bg, fg=fg)
        self.pause_button.configure(text="继续" if self.paused else "暂停")
        self._status_visual = (text, bg, fg)
        self._refresh_overlay()

        if self.error_message:
            self.source_label.configure(text=self.error_message, fg=ROSE)
            self.detail_label.configure(text="请检查依赖文件或重新启动；也可以点击“选择窗口”重新指定来源。", fg=ROSE)
            return
        if self.start_banner:
            self.source_label.configure(
                text="已检测到「对局开始」横幅，等待进入出牌阶段…",
                fg=LIME,
            )
        elif self.paused:
            self.source_label.configure(text="已暂停 · 当前显示最后一次识别结果", fg=AMBER)
        elif not self.no_table and self.target:
            target = self.target
            label = target.get("label", "牌桌窗口")
            self.source_label.configure(
                text=f"识别来源：{label}  ·  上次识别 {self.read_ms:.0f} ms  ·  自动扫描中",
                fg=MUTED,
            )
        else:
            self.source_label.configure(
                text=self.status_message or "没有检测到牌桌，等待游戏窗口…", fg=MUTED
            )

        if self.start_banner:
            detail, detail_fg = (
                "已识别「对局开始」横幅；横幅结束后会用当前手牌、底牌和人数自动建立记牌本。",
                LIME,
            )
        elif s.warnings:
            detail, detail_fg = "识别中：" + "、".join(s.warnings) + "，等下一帧自动重试", AMBER
        elif s.notes:
            detail, detail_fg = "已修正/推测：" + "；".join(s.notes[-2:]), AMBER
        elif s.stage == "starting":
            detail, detail_fg = s.detail, AMBER
        elif s.stage == "finished":
            detail, detail_fg = s.detail + " · 下一局发牌时会自动开始新的记牌本", LIME
        elif s.stage == "bidding":
            detail, detail_fg = "等待地主和底牌确定；此时不需要手动操作。", MUTED
        else:
            detail, detail_fg = (
                "只读屏幕，不会阻止系统录屏；点“显示悬浮”打开可拖动的置顶余牌条，默认停在牌桌右上角安全空位。",
                FAINT,
            )
        self.detail_label.configure(text=detail, fg=detail_fg)

    # --------------------------------------------------------------- actions
    def toggle_pause(self) -> None:
        if self.worker is None or not self.worker.is_alive():
            self.paused = False
            self._start_worker()
            self._update_status()
            return
        self.paused = not self.paused
        if self.paused:
            self.worker.pause()
        else:
            self.worker.resume()
        self._update_status()

    def reset_deal(self) -> None:
        self.snapshot = TrackerSnapshot()
        self._last_history_sig = None
        self.target = None
        self.no_table = True
        self.start_banner = False
        if self.worker is not None and self.worker.is_alive():
            self.worker.reset_deal()
        else:
            self._start_worker()
        self._apply_snapshot()
        self._update_status()

    # ------------------------------------------------------------- floating HUD
    def _overlay_state_path(self) -> Path:
        override = os.environ.get("AUTOCOUNTER_OVERLAY_STATE")
        if override:
            return Path(override)
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local) / "EndfieldBandUprisingCounter" / "overlay.json"

    def _overlay_hidden(self) -> None:
        try:
            self.overlay_button.configure(text="显示悬浮")
        except Exception:
            pass

    def toggle_overlay(self) -> None:
        if self.overlay.visible:
            self.overlay.hide()
            return
        self.overlay.show()
        self.overlay_button.configure(text="隐藏悬浮")
        self._refresh_overlay()

    def _overlay_target_rect(self) -> tuple[int, int, int, int]:
        target = self.target
        if target and target.get("width") and target.get("height"):
            return (
                int(target.get("left", 0)),
                int(target.get("top", 0)),
                int(target["width"]),
                int(target["height"]),
            )
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _refresh_overlay(self) -> None:
        overlay = getattr(self, "overlay", None)
        if overlay is None or not overlay.visible:
            return
        left, top, width, height = self._overlay_target_rect()
        overlay.render(
            self.snapshot,
            self._status_visual,
            left,
            top,
            width,
            height,
        )

    def open_source_dialog(self) -> None:
        if self._source_dialog is not None and self._source_dialog.winfo_exists():
            self._source_dialog.lift()
            return
        dialog = tk.Toplevel(self.root)
        self._source_dialog = dialog
        dialog.title("选择识别窗口")
        dialog.configure(bg=BG)
        dialog.transient(self.root)
        dialog.resizable(False, False)

        wrap = tk.Frame(dialog, bg=BG)
        wrap.pack(fill="both", expand=True, padx=self.px(16), pady=self.px(14))
        self._label(
            wrap,
            "选择 “自动寻找牌桌”，或指定一个可见游戏窗口。\n只读取所选窗口的客户区画面；窗口被挡住或最小化时无法识别。",
            bg=BG,
            fg=TEXT_SOFT,
            font=self._font("ui", 9),
            justify="left",
        ).pack(anchor="w", pady=(0, self.px(8)))

        windows = list_capture_windows(self.exclude_hwnd)
        options = ["自动寻找牌桌（推荐）"] + [item.label for item in windows]
        listbox = tk.Listbox(
            wrap,
            bg=PANEL_2,
            fg=TEXT_SOFT,
            selectbackground="#334520",
            selectforeground=TEXT,
            highlightthickness=1,
            highlightbackground=BORDER,
            bd=0,
            font=self._font("ui", 9),
            activestyle="none",
            height=min(8, max(3, len(options))),
            width=64,
            selectmode="browse",
        )
        listbox.pack(fill="x")
        for option in options:
            listbox.insert("end", option)
        listbox.selection_set(0)
        pinned = getattr(self.worker, "pinned_hwnd", None)
        if pinned:
            for i, item in enumerate(windows, start=1):
                if item.hwnd == pinned:
                    listbox.selection_clear(0, "end")
                    listbox.selection_set(i)
                    listbox.see(i)
                    break

        note = self._label(
            wrap,
            "提示：先切到游戏确认窗口可见，再回到这里选择。",
            bg=BG,
            fg=MUTED,
            font=self._font("ui", 8),
        )
        note.pack(anchor="w", pady=(self.px(7), self.px(7)))

        actions = tk.Frame(wrap, bg=BG)
        actions.pack(fill="x")

        def confirm(_event=None):
            selection = listbox.curselection()
            chosen_hwnd = None
            if selection and selection[0] > 0:
                chosen_hwnd = windows[selection[0] - 1].hwnd
            self._set_pinned(chosen_hwnd)
            dialog.destroy()

        self._button(actions, "使用所选", confirm, primary=True, small=True).pack(side="right")
        self._button(actions, "取消", dialog.destroy, small=True).pack(side="right", padx=(0, self.px(6)))
        listbox.bind("<Double-Button-1>", confirm)
        dialog.bind("<Return>", confirm)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + self.px(110)
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        dialog.grab_set()
        dialog.focus_force()
        listbox.focus_set()

    def _set_pinned(self, hwnd: int | None) -> None:
        if self.worker is None or not self.worker.is_alive():
            self._start_worker(pinned_hwnd=hwnd)
        else:
            self.worker.set_pinned_window(hwnd)
        self.snapshot = TrackerSnapshot()
        self.target = None
        self.no_table = True
        self._last_history_sig = None
        self._apply_snapshot()
        self.status_message = "正在切换识别来源…"
        self._update_status()

    # ----------------------------------------------------------------- close
    def close(self) -> None:
        if self.closing:
            return
        self.closing = True
        if self._poll_after_id:
            try:
                self.root.after_cancel(self._poll_after_id)
            except Exception:
                pass
        if self.worker is not None and self.worker.is_alive():
            self.worker.stop()
        try:
            self.root.destroy()
        except Exception:
            pass


def launch_gui() -> int:
    import argparse

    parser = argparse.ArgumentParser(add_help=False)
    parser.parse_known_args()
    root = tk.Tk()
    app = AutoCounterApp(root)
    # Keep `app` alive for the lifetime of Tk's main loop.
    root._app = app  # type: ignore[attr-defined]
    root.mainloop()
    return 0
