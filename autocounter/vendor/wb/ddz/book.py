"""The card counter: my hand, everything that has been played and by whom, and from it all that a player may know."""
from __future__ import annotations

from .rules import DECK, LANDLORD, NONE, N, Kind, add, holds, kind, sub

SIZE = (20, 17, 17)     # cards at the start of play, by role


class Book:
    """One deal from the first play on. Roles are LANDLORD, DOWN and UP, in the order of play."""

    def __init__(self, role: int, hand, bottom, first=()):
        self.role, self.start, self.bottom = role, tuple(hand), tuple(bottom)
        if sum(hand) != SIZE[role] or sum(bottom) != 3:
            raise ValueError(f"{sum(hand)} cards and {sum(bottom)} bottom cards for role {role}")
        self.log = []            # plays in order; the role of number i is i % 3
        for mv in first:
            self.play(mv)

    @property
    def turn(self) -> int:
        return len(self.log) % 3

    def played(self, role: int, upto=None) -> tuple:
        got = NONE
        for mv in self.log[role:upto:3]:
            got = add(got, mv)
        return got

    def left(self, role: int) -> int:
        return SIZE[role] - sum(self.played(role))

    @property
    def hand(self) -> tuple:
        return sub(self.start, self.played(self.role))

    @property
    def rival(self) -> tuple:
        """The play to beat, empty when the player in turn leads."""
        for mv in self.log[:-3:-1]:
            if sum(mv):
                return mv
        return NONE

    @property
    def unseen(self) -> tuple:
        """What the other two hold between them."""
        gone = self.start
        for r in range(3):
            if r != self.role:
                gone = add(gone, self.played(r))
        return sub(DECK, gone)

    @property
    def landlord_has(self) -> tuple:
        """Bottom cards the landlord has not played yet, as far as they can be told: everybody has seen those three."""
        if self.role == LANDLORD:
            return NONE
        # A rank he took from the bottom and has played as often as he can have held it is spent.
        out, played = [], self.played(LANDLORD)
        for r in range(N):
            out.append(max(0, min(self.bottom[r] - played[r], self.unseen[r])))
        return tuple(out)

    @property
    def over(self):
        """The role that is out of cards, or None."""
        for r in range(3):
            if self.left(r) <= 0:
                return r
        return None

    def problem(self, mv, role=None) -> str:
        """Why this play cannot be what was played, or an empty text."""
        role = self.turn if role is None else role
        if sum(mv) > self.left(role):
            return "more cards than that player holds"
        if not holds(self.hand if role == self.role else self.unseen, mv):
            return "cards that player cannot hold"
        if not sum(mv) and not sum(self.rival):
            return "a pass on an empty table"
        return ""

    def play(self, mv):
        why = self.problem(tuple(mv))
        if why:
            raise ValueError(why)
        self.log.append(tuple(mv))

    def last(self, role: int):
        """The last play of a role in this deal, or None."""
        n = len(self.log)
        k = next((i for i in range(n - 1, max(-1, n - 4), -1) if i % 3 == role), None)
        return None if k is None else self.log[k]


def is_bomb(mv) -> bool:
    return kind(mv).name in ("bomb", "rocket")


__all__ = ["Book", "Kind", "SIZE", "is_bomb"]
