"""Read-only Windows screen capture helpers.

No input is sent to the game and no game memory/files are read.  The app only
looks at pixels of visible windows that look like a 16:9 or 16:10 card table.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

from .layouts import aspect_kind

APP_TITLE = "环带斗牌 · 自动记牌器"


def enable_dpi_awareness() -> None:
    """Make Win32 window rectangles and mss pixels use the same coordinate space."""
    try:
        # Per-monitor aware v2.  Negative pseudo-handle -4.
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


@dataclass(frozen=True)
class CaptureWindow:
    hwnd: int
    title: str
    left: int
    top: int
    width: int
    height: int
    kind: str = "window"  # window | monitor

    @property
    def bbox(self) -> dict:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}

    @property
    def label(self) -> str:
        if self.kind == "monitor":
            return f"主显示器（{self.width}×{self.height}）"
        title = self.title if len(self.title) <= 28 else self.title[:25] + "…"
        return f"{title}（{self.width}×{self.height}）"


def _win32():
    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    try:
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        pass
    return user32


def _title_of(user32, hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 2)
    user32.GetWindowTextW(hwnd, buffer, length + 2)
    return buffer.value.strip()


def candidate_from_hwnd(hwnd: int, exclude_hwnd: int | None = None) -> CaptureWindow | None:
    user32 = _win32()
    if exclude_hwnd and int(hwnd) == int(exclude_hwnd):
        return None
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    try:
        cloaked = wintypes.DWORD(0)
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)  # DWMWA_CLOAKED
        )
        if result == 0 and cloaked.value:
            return None
    except Exception:
        pass
    title = _title_of(user32, hwnd)
    if not title or title in ("Program Manager", "Windows Input Experience"):
        return None
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    width, height = int(rect.right - rect.left), int(rect.bottom - rect.top)
    if width < 800 or height < 450:
        return None
    kind = aspect_kind(width, height)
    if kind == "other":
        return None
    point = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
        return None
    return CaptureWindow(int(hwnd), title, int(point.x), int(point.y), width, height, "window")


def list_capture_windows(exclude_hwnd: int | None = None) -> list[CaptureWindow]:
    """Visible top-level windows whose client area has a 16:9 or 16:10 aspect."""
    user32 = _win32()
    found: list[CaptureWindow] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback_type
    def callback(hwnd, _lparam):
        candidate = candidate_from_hwnd(hwnd, exclude_hwnd)
        if candidate is not None:
            found.append(candidate)
        return True

    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumWindows(callback, 0)
    # Keep one entry per title+geometry; some launchers expose helper windows.
    unique: dict[tuple, CaptureWindow] = {}
    for item in found:
        unique[(item.title, item.left, item.top, item.width, item.height)] = item
    return sorted(unique.values(), key=lambda item: item.width * item.height, reverse=True)


class ScreenCapture:
    """Small mss wrapper. Create and use it in the worker thread only."""

    def __init__(self) -> None:
        import mss

        self._mss = mss.mss()
        self._monitor: CaptureWindow | None = None
        try:
            monitor = self._mss.monitors[1]
            self._monitor = CaptureWindow(
                hwnd=0,
                title="主显示器",
                left=int(monitor["left"]),
                top=int(monitor["top"]),
                width=int(monitor["width"]),
                height=int(monitor["height"]),
                kind="monitor",
            )
        except Exception:
            self._monitor = None

    def close(self) -> None:
        try:
            self._mss.close()
        except Exception:
            pass

    @property
    def primary_monitor(self) -> CaptureWindow | None:
        return self._monitor

    def grab(self, target: CaptureWindow):
        import cv2
        import numpy as np

        shot = self._mss.grab(target.bbox)
        frame = np.asarray(shot)  # BGRA
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)

    def candidates(self, exclude_hwnd: int | None = None) -> list[CaptureWindow]:
        result = list_capture_windows(exclude_hwnd)
        if self._monitor is not None:
            result.append(self._monitor)
        return result


def exclude_own_window_from_capture(root) -> bool:
    """Ask DWM to hide this Tk window from screen capture (WDA_EXCLUDEFROMCAPTURE)."""
    try:
        root.update_idletasks()
        user32 = ctypes.windll.user32
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        hwnd = user32.GetAncestor(int(root.winfo_id()), 2)  # GA_ROOT
        if not hwnd:
            hwnd = int(root.winfo_id())
        return bool(user32.SetWindowDisplayAffinity(hwnd, 0x11))
    except Exception:
        return False
