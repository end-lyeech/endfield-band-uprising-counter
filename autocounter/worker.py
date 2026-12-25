"""Background screen monitor.  Only recognizes pixels; never sends input."""
from __future__ import annotations

import queue
import threading
import time

from .capture import CaptureWindow, ScreenCapture, candidate_from_hwnd
from .layouts import aspect_kind
from .start_banner import looks_like_start_banner
from .tracker import AutoCounter


class TableReader:
    """Lazy-loading wrapper around the vendored glyph model and table reader."""

    def __init__(self) -> None:
        from .vendor.wb.ddz.table import Eyes
        from .vendor.wb.glyphs import Glyphs

        self.glyphs = Glyphs(threads=2)
        self.eyes = Eyes(self.glyphs)

    def reset_seen(self) -> None:
        self.eyes.seen = None

    def read(self, image):
        height, width = image.shape[:2]
        kind = aspect_kind(width, height)
        if kind == "other":
            return None
        from .layouts import layout_for

        with layout_for(width, height):
            return self.eyes(image)


class MonitorWorker(threading.Thread):
    """Polls capture → table reader → AutoCounter and publishes UI snapshots."""

    def __init__(
        self,
        output: queue.Queue,
        exclude_hwnd: int | None = None,
        pinned_hwnd: int | None = None,
        interval: float = 0.45,
    ) -> None:
        super().__init__(name="band-uprising-monitor", daemon=True)
        self.output = output
        self.commands: queue.Queue = queue.Queue()
        self.exclude_hwnd = exclude_hwnd
        self.pinned_hwnd = pinned_hwnd
        self.interval = max(0.2, float(interval))
        self.counter = AutoCounter()
        self._locked: CaptureWindow | None = None
        self._stop = threading.Event()

    # ---- commands from the UI ------------------------------------------------
    def pause(self) -> None:
        self.commands.put(("pause", None))

    def resume(self) -> None:
        self.commands.put(("resume", None))

    def reset_deal(self) -> None:
        self.commands.put(("reset", None))

    def set_pinned_window(self, hwnd: int | None) -> None:
        self.commands.put(("pin", hwnd))

    def stop(self) -> None:
        self._stop.set()
        self.commands.put(("stop", None))

    def _emit(self, event: dict) -> None:
        event.setdefault("at", time.time())
        try:
            self.output.put_nowait(event)
        except queue.Full:
            pass

    def _candidate_for_locked(self) -> CaptureWindow | None:
        if self._locked is None:
            return None
        if self._locked.kind == "monitor":
            return self._locked
        fresh = candidate_from_hwnd(self._locked.hwnd, self.exclude_hwnd)
        if fresh is None:
            return None
        return fresh

    def _target_payload(self, target: CaptureWindow) -> dict:
        return {
            "hwnd": target.hwnd,
            "title": target.title,
            "label": target.label,
            "left": target.left,
            "top": target.top,
            "width": target.width,
            "height": target.height,
            "kind": target.kind,
        }

    def run(self) -> None:
        self._emit({"type": "status", "message": "正在加载本地识别模型…"})
        try:
            reader = TableReader()
            capture = ScreenCapture()
        except Exception as error:  # missing native library etc.
            self._emit({"type": "error", "message": f"无法初始化屏幕识别：{error}"})
            return
        self._emit({"type": "status", "message": "识别模型已就绪，正在寻找牌桌…"})

        paused = False
        scanning = 0
        next_poll = time.perf_counter()
        try:
            while not self._stop.is_set():
                # Drain all pending UI commands before every frame.
                while True:
                    try:
                        command, value = self.commands.get_nowait()
                    except queue.Empty:
                        break
                    if command == "stop":
                        return
                    if command == "pause":
                        paused = True
                        self._emit({"type": "status", "message": "已暂停屏幕监测"})
                    elif command == "resume":
                        paused = False
                        next_poll = time.perf_counter()
                        self._emit({"type": "status", "message": "继续监测屏幕"})
                    elif command == "reset":
                        self.counter.reset()
                        self._locked = None
                        reader.reset_seen()
                        next_poll = time.perf_counter()
                        self._emit(
                            {
                                "type": "reset",
                                "message": "记牌本已重置；若当前已经开打，将从下一局发牌开始自动记牌",
                            }
                        )
                    elif command == "pin":
                        self.pinned_hwnd = value
                        self._locked = None
                        scanning = 0
                        next_poll = time.perf_counter()
                        self._emit(
                            {
                                "type": "status",
                                "message": "已更换识别来源" if value else "已切换为自动寻找牌桌",
                            }
                        )

                if paused:
                    self._stop.wait(0.08)
                    continue

                now = time.perf_counter()
                if now < next_poll:
                    self._stop.wait(min(0.08, next_poll - now))
                    continue
                poll_start = time.perf_counter()

                candidates: list[CaptureWindow] = []
                target_error = ""
                if self.pinned_hwnd is not None:
                    target = candidate_from_hwnd(self.pinned_hwnd, self.exclude_hwnd)
                    if target is not None:
                        candidates = [target]
                    else:
                        target_error = "所选窗口当前不可用（可能已最小化或关闭）"
                elif self._locked is not None:
                    target = self._candidate_for_locked()
                    if target is not None:
                        candidates = [target]
                    else:
                        self._locked = None
                        reader.reset_seen()
                if not candidates and self.pinned_hwnd is None:
                    candidates = capture.candidates(self.exclude_hwnd)
                    # The monitor fallback is already last; limit expensive probes.
                    candidates = candidates[:7]

                found = None
                banner_target = None
                for candidate in candidates:
                    try:
                        image = capture.grab(candidate)
                    except Exception:
                        continue
                    if image is None or getattr(image, "size", 0) == 0:
                        continue
                    started = time.perf_counter()
                    try:
                        view = reader.read(image)
                    except Exception as error:
                        target_error = f"识别器异常：{error}"
                        continue
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                    if view is None:
                        if banner_target is None and looks_like_start_banner(image):
                            banner_target = candidate
                        continue
                    snapshot = self.counter.update(view)
                    self._locked = candidate
                    found = (candidate, snapshot, elapsed_ms, view)
                    break

                if found is not None:
                    target, snapshot, elapsed_ms, view = found
                    scanning = 0
                    self._emit(
                        {
                            "type": "frame",
                            "snapshot": snapshot,
                            "target": self._target_payload(target),
                            "read_ms": round(elapsed_ms, 1),
                            "warnings": snapshot.warnings,
                            "view": {
                                "landlord": view.landlord,
                                "turn": view.turn,
                                "left": dict(view.left),
                                "bottom_visible": view.bottom is not None,
                            },
                        }
                    )
                elif banner_target is not None:
                    # The 「对局开始」 splash dims the table, so no View can
                    # be read while it is visible.  Use the banner itself as
                    # the start signal and keep watching this game window.
                    self._locked = banner_target
                    scanning = 0
                    self._emit(
                        {
                            "type": "start_banner",
                            "target": self._target_payload(banner_target),
                            "message": "已检测到「对局开始」横幅，等待进入出牌阶段…",
                        }
                    )
                else:
                    scanning += 1
                    # If a formerly valid table window now shows a lobby/desktop,
                    # release the lock after a few frames and look for another.
                    if scanning % 8 == 0 and self._locked is not None and self.pinned_hwnd is None:
                        self._locked = None
                        reader.reset_seen()
                    if scanning == 1 or scanning % 8 == 0:
                        self._emit(
                            {
                                "type": "no_table",
                                "message": target_error or "没有检测到环带斗牌牌桌，等待游戏窗口…",
                            }
                        )
                next_poll = poll_start + self.interval
        except Exception as error:  # keep the UI alive with an actionable message
            self._emit({"type": "error", "message": f"屏幕监测已停止：{error}"})
        finally:
            try:
                capture.close()
            except Exception:
                pass
