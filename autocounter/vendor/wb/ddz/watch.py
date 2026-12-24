"""Follows a deal from picture to picture and keeps the book: who took it, who played what, who passed."""
from __future__ import annotations

from .book import Book
from .rules import DECK, NONE, add, beats, holds, legal, show, sub
from .table import ME, PASS, SEATS, TAKE, View


class Watch:
    PATIENCE = 8       # pictures to wait for cards that cannot be read before the likeliest play is written down instead

    def __init__(self):
        self.reset()
        self.notes = []          # what had to be guessed or put right, for the record

    def reset(self):
        self.book, self.lord = None, None
        self.first = None        # my 17 cards, seen before anybody played
        self.bids = {}
        self.late = False        # the deal was under way already when the helper came to it
        self.guessed = set()     # numbers of the plays that were not read but guessed
        self.clear = set()       # seats whose place has been seen empty since their last play: what stands there is new
        self.before, self.waited, self.odd, self.other = None, 0, None, None

    def seat(self, role: int) -> int:
        return (self.lord + role) % 3

    def role(self, seat: int) -> int:
        return (seat - self.lord) % 3

    def __call__(self, v: View):
        left = tuple(v.left.get(s) for s in SEATS)
        steady, self.before = left == self.before and None not in left, left
        if v.landlord is None:
            if v.hidden or (steady and sum(left) == 51):
                if self.lord is not None:
                    self.reset()
                    self.before = left
                if v.cards and sum(v.cards) == 17:
                    self.first = v.cards
                for s in SEATS:
                    if v.plays.get(s) in (PASS, TAKE):
                        self.bids[s] = v.plays[s]
            return
        if not steady:
            return
        if self.lord not in (None, v.landlord) or (self.book and any(left[s] > self.book.left(self.role(s)) for s in SEATS)):
            self.reset()                 # another deal, whose beginning was not seen
            self.before = left
        self.lord = v.landlord
        for s in SEATS:
            if v.plays.get(s) is None or v.turn == s:
                self.clear.add(s)
        if self.book is None and not self._open(v, left):
            return
        for _ in range(6):
            if self.book.over is not None or not self._next(v, left):
                break
        self._check_hand(v, left)
        self._check_table(v, left)

    def _open(self, v, left) -> bool:
        if v.bottom is None:
            return False
        me = self.role(ME)
        full = self.first and (add(self.first, v.bottom) if me == 0 else self.first)
        if not full and v.cards and sum(v.cards) == left[ME] == (20 if me == 0 else 17):
            full = v.cards
        if not full or not holds(DECK, full):
            self.late = sum(left) < 54
            return False
        if v.cards and sum(v.cards) == left[ME] == sum(full):
            full = v.cards               # a second look at the same cards
        self.book = Book(me, full, v.bottom)
        return True

    def _next(self, v, left) -> bool:
        """Writes down the play of the player in turn if the picture shows it."""
        b = self.book
        s = self.seat(b.turn)
        drop, shown, lead = b.left(b.turn) - left[s], v.plays.get(s), not sum(b.rival)
        new = s in self.clear or shown != (PASS if b.last(b.turn) == NONE else b.last(b.turn))
        if drop > 0:
            got = None
            if s == ME and v.cards and sum(v.cards) == left[ME]:
                gone = sub(b.hand, v.cards)
                got = gone if min(gone) >= 0 else None
            if got is None and isinstance(shown, tuple) and sum(shown) == drop and new:
                got = shown
            if got and b.problem(got) and s != ME:
                self._guess_again(got)
            if got and not b.problem(got) and (lead or beats(got, b.rival) or self.waited >= 2):
                return self._write(got, s)
            self.waited += 1
            if self.waited < self.PATIENCE:
                return False
            guess = self._guess(drop)
            self.notes.append(f"第 {len(b.log) + 1} 手没读清，按 {show(guess) if guess else '?'} 记")
            self.guessed.add(len(b.log))
            return guess is not None and self._write(guess, s)
        if drop < 0 or lead:
            return False
        after = [self.seat(b.turn + k) for k in (1, 2)]
        # The clock of the player before stays for a moment after the play: it counts only when it does not go away.
        self.waited = self.waited + 1 if v.turn == after[1] else 0
        moved_on = v.turn == after[0] or self.waited > 3 or left[after[0]] < b.left((b.turn + 1) % 3)
        if (shown == PASS and new) or moved_on:
            return self._write(NONE, s)
        return False

    def _check_table(self, v, left):
        """At my turn the last plays of the other two lie side by side: the book is put right when it says otherwise."""
        b = self.book
        shown = [v.plays.get(self.seat(b.role + k)) for k in (1, 2)]
        want = [NONE if p == PASS else p for p in shown]
        mine = next((i for i in range(len(b.log) - 1, -1, -1) if i % 3 == b.role), None)
        if not v.my_play or b.over is not None or mine is None or not all(p == PASS or isinstance(p, tuple) and sum(p) for p in shown):
            self.other = None
            return
        log = b.log[:mine + 1] + want
        twice, self.other = log == self.other, log
        if log == b.log or not twice:
            return
        trial = Book(b.role, b.start, b.bottom, log)
        if all(trial.left(self.role(s)) == left[s] for s in SEATS) and min(trial.unseen) >= 0:
            self.notes.append(f"第 {mine + 2}、{mine + 3} 手和桌上不一样，按画面改")
            b.log[:] = log
            self.waited = 0

    def _write(self, mv, seat) -> bool:
        self.book.log.append(tuple(mv))
        self.clear.discard(seat)
        self.waited = 0
        return True

    def _guess_again(self, got):
        """The cards that lie there now cannot be left if a play before was what had been guessed: other cards then."""
        b = self.book
        for i in sorted(self.guessed):
            old, n = b.log[i], sum(b.log[i])
            pool = [u + o - g for u, o, g in zip(b.unseen, old, got)]
            if min(pool) < 0 or sum(pool) < n:
                continue
            rival = next((m for m in b.log[max(0, i - 2):i][::-1] if sum(m)), NONE)
            new = self._some(pool, rival, n)
            b.log[i] = new
            self.notes.append(f"第 {i + 1} 手改猜 {show(new)}")
            return

    def _guess(self, n):
        """Some play of n cards that this player can have made."""
        b = self.book
        pool = b.hand if b.turn == b.role else b.unseen
        return self._some(pool, b.rival, n)

    @staticmethod
    def _some(pool, rival, n):
        """A play of n of these cards by the rules; where the rules know none, the lowest cards."""
        pool = tuple(pool)
        fits = [m for m in legal(pool, rival) if sum(m) == n] or [m for m in legal(pool) if sum(m) == n]
        if fits:
            return fits[0]
        out, k = [0] * 15, n
        for r in range(15):
            out[r] = min(pool[r], k)
            k -= out[r]
        return tuple(out) if not k else None

    def _check_hand(self, v, left):
        """My own cards in the picture have the last word."""
        b = self.book
        odd = v.cards if v.cards and sum(v.cards) == left[ME] == sum(b.hand) and v.cards != b.hand else None
        twice, self.odd = odd is not None and odd == self.odd, odd
        if twice and holds(sub(DECK, b.played(1 if b.role == 0 else 0)), odd):
            self.notes.append("手牌和记的不一样，按画面改")
            b.start = add(odd, b.played(b.role))
