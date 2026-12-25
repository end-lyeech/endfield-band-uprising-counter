"""Compact always-on-top HUD that does not cover any recognised table region.

v1.0.2 keeps the useful always-on-top view without the capture-exclusion API
that made Windows Game Bar / Snipping Tool refuse to record the desktop.  The
HUD lives in the unused top-right corner of the game window: outside the hand,
bottom-card, played-row, clock, count and badge regions read by the table
recogniser.  Game footage and the HUD remain visible in screen recordings.
v1.0.3 makes the HUD draggable, remembers its position, and refuses drops that
would cover any of those recognised regions.
"""
from __future__ import annotations

import ctypes
import json
import time
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont

from .tracker import TrackerSnapshot, counts_text

NAMES = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2", "小王", "大王")

# These are pixels of a 1280-wide game client; the HUD scales with the game.
BASE_WIDTH = 460
BASE_HEIGHT = 124
MARGIN_RIGHT = 12
MARGIN_TOP = 8

BG = "#0b0f0c"
PANEL = "#151c16"
PANEL_2 = "#101611"
TILE = "#1a241c"
TILE_ZERO = "#111711"
BORDER = "#2a362d"
TEXT = "#eef2e7"
TEXT_SOFT = "#b9c3b5"
MUTED = "#879584"
FAINT = "#5e6c60"
LIME = "#ccf25c"
AMBER = "#ffb452"
ROSE = "#ff887b"

# A dragged HUD is allowed in the unread top band or anywhere outside the game.
# Inside the game, everything below this band (cards, plays, counts, timers)
# and the top-centre bottom-card area are protected from the HUD.
SAFE_TOP_BAND = 215
TOP_CENTRE_LEFT = 480
TOP_CENTRE_RIGHT = 800
TOP_CENTRE_BOTTOM = 190


def overlay_rect(left: int, top: int, width: int, height: int) -> tuple[int, int, int, int]:
    """Return screen (x, y, width, height) for the HUD inside a target window.

    The placement is relative to the game *client* area, so it follows the
    window when it is moved and stays outside the recogniser's ROIs at every
    supported size (>= 800x450, 16:9 or 16:10).
    """
    scale = max(0.25, float(width) / 1280.0)
    hud_w = max(1, round(BASE_WIDTH * scale))
    hud_h = max(1, round(BASE_HEIGHT * scale))
    x = int(round(left + width - hud_w - MARGIN_RIGHT * scale))
    y = int(round(top + MARGIN_TOP * scale))
    return x, y, hud_w, hud_h


def overlay_overlaps_reading_area(
    x: int, y: int, w: int, h: int, left: int, top: int, width: int, height: int
) -> bool:
    """True when a HUD rectangle would cover a region the table reader samples."""
    if width <= 0 or height <= 0:
        return False
    scale = max(0.25, float(width) / 1280.0)
    bx0, bx1 = (x - left) / scale, (x + w - left) / scale
    by0, by1 = (y - top) / scale, (y + h - top) / scale
    if bx1 <= 0 or bx0 >= 1280 or by1 <= 0 or by0 >= height / scale:
        return False
    if by1 > SAFE_TOP_BAND:
        return True
    return by0 < TOP_CENTRE_BOTTOM and bx1 > TOP_CENTRE_LEFT and bx0 < TOP_CENTRE_RIGHT


class CompactOverlay:
    """A small draggable top-right HUD drawn on a Tk canvas."""

    def __init__(
        self,
        root: tk.Tk,
        family: str,
        display_family: str,
        on_hide,
        state_path: Path | str | None = None,
        on_position_changed=None,
    ) -> None:
        self.root = root
        self.family = family
        self.display_family = display_family
        self.on_hide = on_hide
        self.state_path = Path(state_path) if state_path else None
        self.on_position_changed = on_position_changed
        self.visible = False
        self._scale = 0.0
        self.fonts: dict[str, tkfont.Font] = {}
        self.manual_position: tuple[int, int] | None = self._load_position()
        self.dragging = False
        self._drag_start: tuple[int, int, int, int] | None = None
        self._drag_origin_manual: tuple[int, int] | None = None
        self._drag_moved = False
        self._window_pos: tuple[int, int] | None = None
        self._last_target: tuple[int, int, int, int] | None = None
        self._hud_size: tuple[int, int] = (0, 0)
        self._hide_bounds: tuple[int, int, int, int] | None = None
        self._notice = ""
        self._notice_until = 0.0

        win = tk.Toplevel(root)
        self.win = win
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            win.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        win.configure(bg=BG)
        self.canvas = tk.Canvas(win, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.tag_bind("hide", "<Button-1>", lambda _event: self.hide())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._reset_position)
        win.update_idletasks()
        self._make_noactivate()
        self._configure_fonts(1.0)

    # ------------------------------------------------------------------ window
    def _window_hwnd(self) -> int:
        try:
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p
            return int(user32.GetAncestor(int(self.win.winfo_id()), 2) or self.win.winfo_id())
        except Exception:
            return int(self.win.winfo_id())

    def _make_noactivate(self) -> None:
        """Hovering/clicking the HUD must not pull keyboard focus from the game."""
        try:
            user32 = ctypes.windll.user32
            user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            user32.SetWindowLongW.restype = ctypes.c_long
            hwnd = self._window_hwnd()
            style = int(user32.GetWindowLongW(hwnd, -20))
            user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)
        except Exception:
            pass

    def show(self) -> None:
        if self.visible:
            return
        self.visible = True
        self.win.deiconify()
        self.win.lift()
        try:
            self.win.attributes("-topmost", True)
        except tk.TclError:
            pass

    def hide(self) -> None:
        if not self.visible:
            return
        self.visible = False
        self.win.withdraw()
        try:
            self.on_hide()
        except Exception:
            pass

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass

    # ------------------------------------------------------------------ placement
    def _load_position(self) -> tuple[int, int] | None:
        if self.state_path is None:
            return None
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return int(data["x"]), int(data["y"])
        except Exception:
            return None

    def _save_position(self) -> None:
        if self.state_path is None or self.manual_position is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps({"x": self.manual_position[0], "y": self.manual_position[1]}),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _clear_saved_position(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.unlink(missing_ok=True)
        except Exception:
            pass

    def _screen_bounds(self) -> tuple[int, int, int, int]:
        try:
            user32 = ctypes.windll.user32
            user32.GetSystemMetrics.argtypes = [ctypes.c_int]
            user32.GetSystemMetrics.restype = ctypes.c_int
            left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
            width, height = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except Exception:
            pass
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _clamp_position(self, x: int, y: int, w: int, h: int) -> tuple[int, int]:
        screen_left, screen_top, screen_right, screen_bottom = self._screen_bounds()
        x = max(screen_left, min(x, screen_right - w))
        y = max(screen_top, min(y, screen_bottom - h))
        return int(x), int(y)

    def _is_safe_position(self, x: int, y: int, w: int, h: int) -> bool:
        target = self._last_target
        if target is None:
            return True
        left, top, width, height = target
        return not overlay_overlaps_reading_area(x, y, w, h, left, top, width, height)

    def _set_notice(self, text: str) -> None:
        self._notice = text
        self._notice_until = time.monotonic() + 4.0
        try:
            self.root.after(4200, self._expire_notice)
        except Exception:
            pass

    def _expire_notice(self) -> None:
        if time.monotonic() >= self._notice_until:
            self._notice = ""
            self._notify_position_changed()

    def _notify_position_changed(self) -> None:
        if self.on_position_changed is None:
            return
        try:
            self.on_position_changed()
        except Exception:
            pass

    def _on_press(self, event) -> None:
        if not self.visible or self._window_pos is None or self._last_target is None:
            return
        if self._hide_bounds is not None:
            x0, y0, x1, y1 = self._hide_bounds
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                return
        self.dragging = True
        self._drag_moved = False
        self._drag_origin_manual = self.manual_position
        self._drag_start = (event.x_root, event.y_root, self._window_pos[0], self._window_pos[1])

    def _on_drag(self, event) -> None:
        if not self.dragging or self._drag_start is None or self._last_target is None:
            return
        dx = event.x_root - self._drag_start[0]
        dy = event.y_root - self._drag_start[1]
        if abs(dx) < 2 and abs(dy) < 2:
            return
        self._drag_moved = True
        x, y = self._clamp_position(
            self._drag_start[2] + dx, self._drag_start[3] + dy, *self._hud_size
        )
        self.manual_position = (x, y)
        self._window_pos = (x, y)
        try:
            self.win.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def _on_release(self, event) -> None:
        if not self.dragging:
            return
        self.dragging = False
        if not self._drag_moved:
            self.manual_position = self._drag_origin_manual
            self._drag_start = None
            return
        if self._window_pos is None or not self._is_safe_position(*self._window_pos, *self._hud_size):
            origin = self._drag_origin_manual
            if origin is not None and self._is_safe_position(origin[0], origin[1], *self._hud_size):
                self.manual_position = origin
            else:
                self.manual_position = None
                self._clear_saved_position()
            self._set_notice("此处会遮挡牌面，已移回安全区")
        else:
            self._save_position()
        self._drag_start = None
        self._notify_position_changed()

    def _reset_position(self, _event=None) -> None:
        if not self.visible:
            return
        self.manual_position = None
        self._clear_saved_position()
        self._set_notice("已回到右上角安全区")
        self._notify_position_changed()

    # ------------------------------------------------------------------ drawing
    def _configure_fonts(self, scale: float) -> None:
        if self._scale == scale and self.fonts:
            return
        self._scale = scale
        specs = {
            "badge": (self.family, 11, "bold"),
            "stat": (self.family, 11, "bold"),
            "rank": (self.family, 8, "bold"),
            "count": (self.display_family, 16, "bold"),
            "foot": (self.family, 9, "normal"),
            "mini": (self.family, 8, "normal"),
        }
        for name, (family, size, weight) in specs.items():
            px = max(7, int(round(size * scale)))
            if name in self.fonts:
                self.fonts[name].configure(family=family, size=-px, weight=weight)
            else:
                self.fonts[name] = tkfont.Font(self.win, family=family, size=-px, weight=weight)

    @staticmethod
    def _fit(canvas: tk.Canvas, text: str, font: tkfont.Font, max_width: float) -> str:
        if font.measure(text) <= max_width:
            return text
        shortened = text
        while len(shortened) > 1 and font.measure(shortened + "…") > max_width:
            shortened = shortened[:-1]
        return shortened + "…"

    def render(
        self,
        snapshot: TrackerSnapshot,
        status: tuple[str, str, str],
        left: int,
        top: int,
        width: int,
        height: int,
    ) -> None:
        scale = max(0.25, float(width) / 1280.0)
        default_x, default_y, w, h = overlay_rect(left, top, width, height)
        self._last_target = (left, top, width, height)
        self._hud_size = (w, h)
        x, y = default_x, default_y
        if self.manual_position is not None:
            x, y = self._clamp_position(self.manual_position[0], self.manual_position[1], w, h)
            self.manual_position = (x, y)
            if not self.dragging and not self._is_safe_position(x, y, w, h):
                self.manual_position = None
                self._clear_saved_position()
                x, y = default_x, default_y
                self._set_notice("此位置会遮挡牌面，已回到右上角安全区")
        self._window_pos = (x, y)
        geometry = f"{w}x{h}+{x}+{y}"
        try:
            self.win.geometry(geometry)
        except tk.TclError:
            return
        self.canvas.configure(width=w, height=h)
        self._configure_fonts(scale)
        c = self.canvas
        c.delete("all")

        def p(value: float) -> int:
            return int(round(value * scale))

        c.create_rectangle(0, 0, w - 1, h - 1, outline="#435538", width=max(1, p(1)))
        c.create_rectangle(p(2), p(2), w - p(2), h - p(2), outline="#182218", width=1)

        # Header: state badge + the three numbers a player checks at a glance.
        status_text, status_bg, status_fg = status
        badge_font = self.fonts["badge"]
        stat_font = self.fonts["stat"]
        bx, by = p(8), p(5)
        bh = p(22)
        bw = badge_font.measure(status_text) + p(12)
        c.create_rectangle(bx, by, bx + bw, by + bh, fill=status_bg, outline="")
        c.create_text(bx + bw // 2, by + bh // 2, text=status_text, fill=status_fg, font=badge_font)
        cy = by + bh // 2
        hide_w = p(46)
        hide_x = w - hide_w - p(5)
        stat_x = bx + bw + p(7)
        stat_limit = hide_x - p(5)

        def stat(text: str, color: str, font: tkfont.Font = stat_font, gap: int = 10) -> None:
            nonlocal stat_x
            tw = font.measure(text)
            if stat_x + tw > stat_limit:
                return
            c.create_text(stat_x, cy, text=text, fill=color, font=font, anchor="w")
            stat_x += tw + p(gap)

        ready = snapshot.book_ready
        has_landlord = snapshot.landlord is not None
        role = f"我：{snapshot.my_role_label}" if has_landlord else "我：—"
        role_color = LIME if snapshot.my_role == 0 else AMBER if snapshot.my_role == 1 else MUTED
        stat(role, role_color)
        stat(f"外面 {snapshot.outside_total if ready else '—'}", LIME if ready else MUTED, font=stat_font)
        stat(
            f"手牌 {snapshot.hand_count if (ready or snapshot.hand) else '—'}",
            TEXT,
            font=stat_font,
        )

        # Hide control (click target sits on the unread top-right corner).
        c.create_rectangle(hide_x, by, hide_x + hide_w, by + bh, fill=PANEL_2, outline=BORDER, tags="hide")
        c.create_text(
            hide_x + hide_w // 2,
            cy,
            text="隐藏 ×",
            fill=TEXT_SOFT,
            font=self.fonts["mini"],
            tags="hide",
        )
        self._hide_bounds = (hide_x, by, hide_x + hide_w, by + bh)

        # Fifteen remaining-card tiles.
        ty = p(30)
        th = p(52)
        gap = p(2)
        tile_w = (w - p(8) - p(8) - gap * 14) / 15.0
        rank_font, count_font, mini_font = self.fonts["rank"], self.fonts["count"], self.fonts["mini"]
        for i, name in enumerate(NAMES):
            tx = p(8) + i * (tile_w + gap)
            remaining = snapshot.outside.get(name, 0) if ready else None
            zero = remaining == 0
            has_bottom = bool(snapshot.bottom_total and snapshot.bottom.get(name, 0))
            fill = TILE_ZERO if zero else TILE
            edge = AMBER if has_bottom else BORDER
            c.create_rectangle(tx, ty, tx + tile_w, ty + th, fill=fill, outline=edge, width=1)
            c.create_text(
                tx + tile_w / 2,
                ty + p(5),
                text=name,
                fill=AMBER if has_bottom else (FAINT if zero else TEXT_SOFT),
                font=rank_font,
                anchor="n",
            )
            c.create_text(
                tx + tile_w / 2,
                ty + p(21),
                text="—" if remaining is None else str(remaining),
                fill=ROSE if zero else TEXT,
                font=count_font,
                anchor="n",
            )
            if has_bottom:
                c.create_text(
                    tx + tile_w / 2,
                    ty + th - p(3),
                    text="底",
                    fill=AMBER,
                    font=mini_font,
                    anchor="s",
                )

        # Footer: bottom cards and the latest play (or a short drag hint).
        if self._notice and time.monotonic() < self._notice_until:
            footer, footer_fg = self._notice, AMBER
        else:
            bottom_values = tuple(snapshot.bottom.get(name, 0) for name in NAMES)
            bottom_text = counts_text(bottom_values, "未翻开") if snapshot.bottom_total else "未翻开"
            if snapshot.history:
                last = snapshot.history[-1]
                latest = f"{last.get('seat_label', '')} {last.get('text', '')}".strip()
            else:
                latest = "尚无出牌"
            footer = f"底牌 {bottom_text}   ·   最近 {latest}"
            footer_fg = TEXT_SOFT
        footer = self._fit(c, footer, self.fonts["foot"], w - p(16))
        c.create_text(p(8), p(88), text=footer, fill=footer_fg, font=self.fonts["foot"], anchor="nw")
