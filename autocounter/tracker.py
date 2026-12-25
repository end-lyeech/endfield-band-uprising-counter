"""The autonomous card ledger: turns table views into remaining-card counts.

The tracking state machine is the MIT-licensed ``Watch`` / ``Book`` pair from
the YuuseiP reference helper, vendored in ``autocounter/vendor``.  This module
exposes a display-friendly snapshot; it never reads game memory or sends input.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from .vendor.wb.ddz.rules import N, NAMES, NONE
from .vendor.wb.ddz.table import PASS, TAKE
from .vendor.wb.ddz.watch import Watch

SEAT_LABELS = ("我", "左家", "右家")
SEAT_SHORT = ("我", "左", "右")
ROLE_LABELS = ("地主", "农民")


def counts_dict(values) -> dict[str, int]:
    return {NAMES[i]: int(values[i]) for i in range(N)}


def counts_text(values, empty: str = "无") -> str:
    """High to low, with an explicit multiplication sign for duplicates."""
    parts = []
    for rank in range(N - 1, -1, -1):
        amount = int(values[rank])
        if amount:
            parts.append(f"{NAMES[rank]}×{amount}" if amount > 1 else NAMES[rank])
    return " · ".join(parts) if parts else empty


def cards_text(values) -> str:
    if values is None:
        return "—"
    if values == PASS:
        return "不出"
    if values == TAKE:
        return "叫地主"
    text = counts_text(values, "")
    return text if text else "不出"


def _play_kind(values) -> str:
    if values is None:
        return "none"
    if values == PASS:
        return "pass"
    if values == TAKE:
        return "take"
    if isinstance(values, tuple):
        if len(values) == N and sum(values):
            return "cards"
        if len(values) == N and not sum(values):
            return "pass"
        return "unreadable"
    return "none"


def infer_landlord_from_start_frame(view) -> int | None:
    """Recover the landlord from 17/17/20 starting hands if the badge was misread.

    At the moment bidding ends exactly one player has 20 cards (the three
    bottom cards went to the landlord) and the other two have 17.  This is
    only a fallback for a single clean opening frame; the normal path still
    uses the badge result from the screen reader.
    """
    if view.landlord is not None or view.hand is None or view.cards is None or view.bottom is None:
        return None
    left = [view.left.get(seat) for seat in range(3)]
    if any(value is None for value in left) or sum(view.cards) != left[0]:
        return None
    if sorted(left) != [17, 17, 20]:
        return None
    return left.index(20)


@dataclass
class TrackerSnapshot:
    stage: str = "idle"  # idle | bidding | starting | playing | finished
    headline: str = "等待牌桌"
    detail: str = ""
    landlord: int | None = None
    my_role: int | None = None
    roles: tuple[str, str, str] = ("", "", "")
    seat_counts: tuple[int, int, int] = (0, 0, 0)
    hand_count: int = 0
    hand: dict[str, int] = field(default_factory=dict)
    hand_initial: dict[str, int] = field(default_factory=dict)
    outside: dict[str, int] = field(default_factory=dict)
    outside_total: int = 0
    played: dict[str, int] = field(default_factory=dict)
    played_total: int = 0
    bottom: dict[str, int] = field(default_factory=dict)
    bottom_total: int = 0
    last_plays: tuple[dict, dict, dict] = field(
        default_factory=lambda: (
            {"kind": "none", "text": "—"},
            {"kind": "none", "text": "—"},
            {"kind": "none", "text": "—"},
        )
    )
    history: list[dict] = field(default_factory=list)
    winner: str | None = None
    winner_seat: int | None = None
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    book_ready: bool = False
    history_len: int = 0
    frames: int = 0
    turn: int | None = None

    @property
    def landlord_label(self) -> str:
        return "—" if self.landlord is None else SEAT_LABELS[self.landlord]

    @property
    def my_role_label(self) -> str:
        return "—" if self.my_role is None else ROLE_LABELS[self.my_role]


class AutoCounter:
    """Consumes table ``View`` objects and maintains a card ledger for one deal."""

    def __init__(self) -> None:
        self.watch = Watch()
        self.view = None
        self.frames = 0
        self.inferred_landlord: int | None = None

    def reset(self) -> None:
        self.watch = Watch()
        self.view = None
        self.frames = 0
        self.inferred_landlord = None

    def update(self, view) -> TrackerSnapshot:
        # A visible landlord/farmer badge is the start signal.  Do not wait
        # for two identical count frames: the first play can already be on
        # screen by the next 0.45 s scan.  Watch still validates that the
        # hand has a legal 17/20-card starting shape before opening a book.
        if view.landlord is None and self.watch.book is not None:
            # The badge can flicker for one frame (hover, animation, reading
            # noise).  Keep using the already known landlord of this book.
            view = copy.copy(view)
            view.landlord = int(self.watch.lord)
            self.inferred_landlord = None
        if view.landlord is None:
            hinted = infer_landlord_from_start_frame(view)
            if hinted is not None:
                view = copy.copy(view)
                view.landlord = hinted
                self.inferred_landlord = hinted
        else:
            self.inferred_landlord = None
        self.view = view
        self.frames += 1
        if view.landlord is not None:
            left = tuple(view.left.get(seat) for seat in range(3))
            if None not in left:
                book = self.watch.book
                new_landlord = self.watch.lord is not None and view.landlord != self.watch.lord
                if book is None or book.over is not None or new_landlord:
                    # Let Watch try to open from this single frame instead of
                    # returning early on its "steady counts" gate.  This is
                    # what makes the role badge itself the start signal.
                    self.watch.before = left
        self.watch(view)
        return self.snapshot()

    def snapshot(self) -> TrackerSnapshot:
        v, w = self.view, self.watch
        s = TrackerSnapshot(frames=self.frames)
        if v is None:
            s.stage = "idle"
            s.headline = "等待牌桌"
            s.detail = "正在寻找环带斗牌窗口"
            return s
        s.turn = int(v.turn) if v.turn is not None else None

        # Update the badge/role information even before the book can be opened.
        if v.landlord is not None:
            s.landlord = int(v.landlord)
            s.my_role = (-s.landlord) % 3  # (my seat 0 - landlord seat) mod 3
            s.roles = tuple(
                ROLE_LABELS[0 if seat == s.landlord else 1] for seat in range(3)
            )  # type: ignore[assignment]
        if v.bottom is not None:
            s.bottom = counts_dict(v.bottom)
            s.bottom_total = int(sum(v.bottom))
        if v.hand is not None:
            s.hand = counts_dict(v.cards or (0,) * N)
            s.hand_count = int(sum(v.cards)) if v.cards is not None else len(v.hand)
        for seat in range(3):
            if v.left.get(seat) is not None:
                s.seat_counts = tuple(
                    int(v.left.get(seat, 0)) if seat == i else s.seat_counts[i] for i in range(3)
                )

        # Transient read failures.  Watch waits for a clearer frame; we do not
        # turn these into permanent warnings.
        if v.hand is None:
            s.warnings.append("手牌暂未读清")
        for seat, play in v.plays.items():
            if _play_kind(play) == "unreadable":
                s.warnings.append(f"{SEAT_LABELS[seat]}出牌暂未读清")

        book = w.book
        if v.landlord is None and book is None:
            s.stage = "bidding"
            s.headline = "抢地主阶段"
            s.detail = "等待地主身份和底牌确定"
            return s
        if book is None:
            s.stage = "starting"
            s.headline = "等待完整开局"
            s.detail = "从发牌开始启动即可自动记牌；若中途打开，等下一局开始"
            s.notes = list(w.notes[-3:])
            return s

        s.book_ready = True
        s.stage = "playing"
        s.headline = "自动记牌中"
        s.landlord = int(w.lord)
        s.my_role = int(book.role)
        s.roles = tuple(
            ROLE_LABELS[0 if seat == s.landlord else 1] for seat in range(3)
        )  # type: ignore[assignment]
        s.hand = counts_dict(book.hand)
        s.hand_count = int(sum(book.hand))
        s.hand_initial = counts_dict(book.start)
        s.outside = counts_dict(book.unseen)
        s.outside_total = int(sum(book.unseen))
        s.bottom = counts_dict(book.bottom)
        s.bottom_total = int(sum(book.bottom))
        s.seat_counts = tuple(
            int(book.left((seat - w.lord) % 3)) for seat in range(3)
        )  # type: ignore[assignment]
        total_played = NONE
        for role in range(3):
            played = book.played(role)
            total_played = tuple(a + b for a, b in zip(total_played, played))
        s.played = counts_dict(total_played)
        s.played_total = int(sum(total_played))

        seats_last = []
        for seat in range(3):
            role = (seat - w.lord) % 3
            mv = book.last(role)
            if mv is None:
                seats_last.append({"kind": "none", "text": "尚未出牌"})
            elif sum(mv) == 0:
                seats_last.append({"kind": "pass", "text": "不出"})
            else:
                seats_last.append({"kind": "cards", "text": cards_text(mv)})
        s.last_plays = tuple(seats_last)  # type: ignore[assignment]

        s.history = []
        for index, mv in enumerate(book.log):
            role = index % 3
            seat = (w.lord + role) % 3
            is_pass = sum(mv) == 0
            s.history.append(
                {
                    "index": index + 1,
                    "seat": seat,
                    "seat_label": SEAT_LABELS[seat],
                    "role": role,
                    "cards": counts_dict(mv),
                    "text": "不出" if is_pass else cards_text(mv),
                    "pass": is_pass,
                    "guessed": index in w.guessed,
                }
            )
        s.history_len = len(s.history)
        if book.over is not None:
            s.stage = "finished"
            s.winner_seat = int((w.lord + book.over) % 3)
            s.winner = "landlord" if book.over == 0 else "farmers"
            s.headline = "地主获胜" if s.winner == "landlord" else "农民获胜"
            s.detail = f"{SEAT_LABELS[s.winner_seat]}已出完手牌"
        else:
            s.headline = "自动记牌中"
            s.detail = "按画面变化自动记入每一手"
        s.notes = list(w.notes[-4:])
        if self.inferred_landlord is not None and s.landlord == self.inferred_landlord:
            s.notes.append("地主标志未读清，按起手牌数推断")
        return s
