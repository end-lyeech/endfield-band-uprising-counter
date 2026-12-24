"""Reads the table of 环带斗牌: my cards, the last play of every seat, the bottom cards, how many cards are left, whose turn
it is and which buttons are lit. All places are pixels of a 1280x720 picture; they come from recordings (docs/DDZ.md).

Seats are 0 me, 1 left, 2 right; play goes 0, 1, 2 round the table.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from ..glyphs import H, W, number, rank_box, small, strip
from .rules import BLACK, NAMES, RED, TWO, counts

PASS, TAKE = "pass", "take"
ME, LEFT, RIGHT = 0, 1, 2
SEATS = (ME, LEFT, RIGHT)
# cards on the table: centre of the row, distance of two cards, width of one, top edge, height of the rank, its offset
ROWS = {ME: (639.9, 25.1, 58.5, 358.0, 17.0, 3.0), LEFT: (514.3, 23.4, 54.5, 248.0, 17.0, 2.0),
        RIGHT: (765.4, 23.4, 54.5, 248.0, 17.0, 2.0)}
LINE = {ME: 27.0, LEFT: 24.0, RIGHT: 24.0}      # from one row of a long play to the next
HIGH = {ME: 66.0, LEFT: 57.0, RIGHT: 57.0}      # height of a card
SLANT = {ME: 0.0, LEFT: -4.5, RIGHT: 4.5}       # its lower end stands this much further right
HAND = (641.3, 36.75, 73.5, 459.5, 28.0, 4.5)
# Below the suit a card is blank, and there a joker has the end of its name: x and y of that patch, from the rank's corner.
UNDER = {ME: (1, 14, 43, 54), LEFT: (-3, 13, 38, 46), RIGHT: (1, 17, 38, 46), "hand": (1, 21, 67, 86), "bottom": (1, 18, 57, 72)}
HAND_WIDTH = 640.0         # from the seventeenth card on the cards move closer together
BOTTOM = (580.0, 68.0, 48.5, 24.0)
# The little card beside a number of cards left (left edge, top), and the middle of the number. A player's own mark moves
# them, and so does the "AI" of the training mode.
COUNTS = {ME: (((638, 577), 675), ((616, 577), 653)), LEFT: (((159, 421), 143), ((139, 421), 124)),
          RIGHT: (((1106, 421), 1138), ((1125, 421), 1156))}
CLOCKS = {ME: (640, 402), LEFT: (442, 268), RIGHT: (838, 268)}
PILLS = {ME: (640, 393), LEFT: (442, 262), RIGHT: (838, 262)}
BADGES = {ME: (605, 585), LEFT: (246, 417), RIGHT: (1033, 417)}
SURE = 0.6


@dataclass
class Card:
    rank: int          # 0..14 as in rules.py
    x: float           # where to click it, parts of the picture
    y: float
    up: bool           # lifted: chosen


@dataclass
class View:
    hand: list | None = None             # Cards from left to right; None when not all could be read
    plays: dict = field(default_factory=dict)     # seat -> counts of the cards, PASS, TAKE, or None for nothing there
    left: dict = field(default_factory=dict)      # seat -> cards left, or None
    bottom: tuple | None = None          # the three cards once they are turned over
    hidden: bool = False                 # the three cards lie face down
    landlord: int | None = None          # seat
    turn: int | None = None              # seat with the clock
    can_play: bool = False               # 「出牌」 is lit: the chosen cards may be played
    my_play: bool = False                # the two buttons of my turn are up
    my_bid: bool = False                 # 「放弃」 and 「夺权」 are up
    can_pass: bool = False
    no_play: bool = False                # 「无牌可出」: the game itself says that nothing I hold beats it

    @property
    def cards(self):
        return None if self.hand is None else counts(c.rank for c in self.hand)


def _white(pic, x0, x1, y0, y1):
    """For every column: is it the white of a card, but for the ink of a rank?"""
    c = np.sort(pic[y0:y1, x0:x1].min(2), 0)
    return c[len(c) // 3:].mean(0) > 195


def _fit(pic, place, most, wide=None, hint=None, span=(3, 15)):
    """(number of cards, distance) of a row of cards around a centre, (0, 0) for none. Rows that have reached their full
    width look the same from outside whatever they hold: there the hint decides."""
    cx, step, width, top, *_ = place
    x0 = max(0, int(cx - 400))
    v = _white(pic, x0, min(W, int(cx + 400)), round(top) + span[0], round(top) + span[1])

    def lit(a, b):
        a, b = max(0, round(a) - x0), min(len(v), round(b) - x0)
        return v[a:b].mean() if b > a else 0.0
    for n in range(most, 0, -1):
        d, w = step, width + step * (n - 1)
        if wide and w > wide:
            if hint and hint != n and width + step * (hint - 1) > wide:
                continue
            d, w = (wide - width) / (n - 1), wide
        a, b = cx - w / 2, cx + w / 2
        if lit(b - width * 0.45, b - 2) > (0.9 if span[0] > 0 else 0.7) and lit(a - 8, a - 3) < 0.3 and lit(b + 3, b + 8) < 0.3 \
                and lit(a + 0.5, a + 3.5) > 0.6 and lit(a, b) > 0.5:
            return n, d
    return 0, 0.0


class Eyes:
    def __init__(self, glyphs):
        self.glyphs = glyphs
        self.seen = None         # the ranks of my hand as they were read last

    def _ranks(self, pic, spots, h, under):
        """(rank, probability) of the card at each (x, y) of its rank's upper left corner; the rank is None where the
        network is not sure, also when it looks a little higher or lower, or to the side."""
        def read(spots):
            return [(t, p) for t, p, _ in self.glyphs.strips([strip(pic, rank_box(x, y, h)) for x, y in spots])] if spots else []
        good = [(t, p) if t in NAMES[:TWO + 1] else (None, 0.0) for t, p in read(spots)]
        votes = [{t: [p]} if t else {} for t, p in good]
        for moves in (((0, -1.5), (0, 1.5)), ((-2, 0), (2, 0), (-2, 1.5), (2, 1.5), (-2, -1.5), (2, -1.5))):
            weak = [i for i, (_, p) in enumerate(good) if p < 0.9]
            again = read([(spots[i][0] + dx, spots[i][1] + dy) for i in weak for dx, dy in moves])
            for k, i in enumerate(weak):
                for t, p in again[k * len(moves):(k + 1) * len(moves)]:
                    if t in NAMES[:TWO + 1]:
                        votes[i].setdefault(t, []).append(p)
                if votes[i]:             # an 8 looks like a 9 from some places, but from more of them like an 8
                    t = max(votes[i], key=lambda t: sum(votes[i][t]))
                    good[i] = t, max(votes[i][t])
        out = []
        for (x, y), (t, p) in zip(spots, good):
            # A joker is read as a J or as nothing. The banner 「无牌可出」 and the bubbles of the players may lie on its patch.
            joker = self._joker(pic, x, y, UNDER[under]) if under is not None and (t in (None, "J") or p < 0.9) else None
            out.append((joker, 1.0) if joker is not None else (NAMES.index(t) if p >= SURE else None, p))
        return out

    @staticmethod
    def _joker(pic, x, y, under):
        """A joker has its name down the left edge where the other cards have a suit and then nothing."""
        x0, x1, y0, y1 = under
        c = pic[round(y + y0):round(y + y1), round(x + x0):round(x + x1)].astype(int)
        if c.size == 0:
            return None
        g = c.min(2)
        ink = g < 0.62 * np.percentile(g, 85)
        if not 0.12 < ink.mean() < 0.5:
            return None
        blue, green, red = c[ink].mean(0)
        return RED if red - green > 25 else BLACK

    def _row(self, pic, seat):
        """The ranks of the cards in front of a seat. More than six lie in rows of six, one below the other around the same
        middle, and the last row holds the rest."""
        cx, step, width, top, h, dx = ROWS[seat]
        for k in (3, 2, 1):
            tops = [top + (i - (k - 1) / 2) * LINE[seat] for i in range(k)]
            lean = [SLANT[seat] * (t - top) / HIGH[seat] for t in tops]          # the cards at the sides stand askew
            n = _fit(pic, (cx + lean[0], step, width, tops[0], h, dx), 6)[0]
            if n and k > 1:
                # The last row is measured along its lower edge, where no other row lies beside it.
                low = round(tops[-1] + HIGH[seat])
                n = _fit(pic, (cx + SLANT[seat] + lean[-1], step, width, low, h, dx), 6, span=(-3, 0))[0] if n == 6 else 0
            if n:
                break
        else:
            return None
        rows = [6] * (k - 1) + [n]
        spots = [(cx + s - (width + step * (m - 1)) / 2 + i * step + dx, t + 3) for m, t, s in zip(rows, tops, lean) for i in range(m)]
        # Where another row lies over the suits, a J cannot be told from a joker by what stands below it.
        hidden = 6 * (k - 1)
        return [r for r, _ in self._ranks(pic, spots[:hidden], h, None) + self._ranks(pic, spots[hidden:], h, seat)]

    def __call__(self, img) -> View | None:
        """What the table shows, or None when this is no table of 环带斗牌."""
        pic = small(img)
        v = View()
        at = {}
        for s in SEATS:
            y = COUNTS[s][0][0][1]
            # mine is centred, so that the plate moves with the number of digits
            at[s] = max((_icon(pic, icon[0] + dx, y), x + dx, y + 7) for icon, x in COUNTS[s] for dx in ((0, 2, 4, 6) if s == ME else (0,)))
        if min(k for k, *_ in at.values()) < 0.45:
            return None
        read = self.glyphs.strips([strip(pic, (at[s][1] / W, at[s][2] / H, 30 / W, 20 / H)) for s in SEATS])
        for s, (t, p, _) in zip(SEATS, read):
            n = number(t)
            v.left[s] = n if p >= SURE and n is not None and n <= 20 else None
        badge = {s: _hue(pic, *BADGES[s]) for s in SEATS}
        lords = [s for s in SEATS if badge[s] == "green"]
        v.landlord = lords[0] if len(lords) == 1 and sum(b == "yellow" for b in badge.values()) == 2 else None
        n, d = _fit(pic, HAND, 20, HAND_WIDTH, v.left[ME])
        if n:
            v.hand = self._hand(pic, n, d)
        for s in SEATS:
            v.plays[s] = self._play(pic, s)
            if v.plays[s] is None and _clock(pic, *CLOCKS[s]):       # a single white card lies in the same place
                v.turn = s
        v.bottom, v.hidden = self._bottom(pic)
        right, left = _hsv(pic, 962, 640, 974, 652), pic[640:675, 40:150].reshape(-1, 3)
        yellow = 25 <= right[0] <= 34 and right[1] > 200
        orange = _hsv(pic, 40, 640, 150, 675)
        stuck = 5 <= orange[0] <= 22 and orange[1] > 150 and orange[2] > 150
        v.no_play = bool(stuck)
        v.can_pass = stuck or (left.std(0).max() < 9 and 45 < left.mean() < 95)
        v.my_bid = 42 <= right[0] <= 62 and right[1] > 90 and right[2] > 150 and v.can_pass
        v.can_play = bool(yellow and right[2] > 200)
        v.my_play = not v.my_bid and bool(yellow and right[2] > 70 or stuck)
        return v

    def _hand(self, pic, n, d):
        cx, _, width, top, h, dx = HAND
        a = cx - (width + d * (n - 1)) / 2
        spots = [(a + i * d + dx, top + 3) for i in range(n)]
        got = self._ranks(pic, spots, h, "hand")
        ups = [False] * n
        # A chosen card is 15 pixels higher: there is ink of its rank above the others. Its white also shows over its right
        # neighbours, which cover the rest of it.
        # 16:10 windows keep the same horizontal layout and move the lower HUD down.
        # Measure the raised-card test relative to the hand top instead of a fixed 16:9 row.
        lift = top - 459.5
        for i, (x, y) in enumerate(spots):
            c = pic[round(448 + lift):round(458 + lift), round(x):round(x + 20)].min(2)
            far = round(x + min(d, 36))                      # white up to there but for the tip of the clock, or it is the end of a card further left
            top_edge = pic[round(443 + lift):round(446 + lift), far - 16:far - 8].min(2)
            ups[i] = bool(np.percentile(c, 60) > 200 and (c < 140).mean() > 0.06 and (top_edge > 190).mean() > 0.35)
        high = [i for i in range(n) if ups[i]]
        for i, new in zip(high, self._ranks(pic, [(spots[i][0], spots[i][1] - 15) for i in high], h, "hand")):
            got[i] = new
        got = [r for r, _ in got]
        if None in got or got != sorted(got, reverse=True):
            # Cards that are being chosen stay the same cards: a few that cannot be read are taken from the picture before.
            if self.seen is None or len(self.seen) != n or sum(g == s for g, s in zip(got, self.seen)) < 0.7 * n:
                return None
            got = self.seen
        self.seen = got
        return [Card(r, (a + i * d + 0.5 * min(d, 36)) / W, 0.72, up) for i, (r, up) in enumerate(zip(got, ups))]

    def _play(self, pic, seat):
        x, y = PILLS[seat]
        if _hue(pic, x - 36, y + 9) == "yellow" or _hue(pic, x - 36, y) == "yellow":
            return TAKE
        area = cv2.cvtColor(pic[y - 20:y + 21, x - 40:x + 41], cv2.COLOR_BGR2GRAY)
        if cv2.matchTemplate(area, _pass_text(seat != ME), cv2.TM_CCOEFF_NORMED).max() > 0.75:
            return PASS
        got = self._row(pic, seat)
        return None if got is None else counts(got) if None not in got else ()

    def _bottom(self, pic):
        x, step, y, h = BOTTOM
        spots = [(x + 3 + i * step, y) for i in range(3)]
        light = [pic[round(y - 1):round(y + 1), round(a + 24):round(a + 50)].min(2).mean() for a, _ in spots]
        blue = [_hsv(pic, a + 4, y + 2, a + 50, y + 70)[0] for a, _ in spots]
        if min(light) > 170:
            got = [r for r, _ in self._ranks(pic, spots, h, "bottom")]
            return (counts(got) if None not in got else None), False
        return None, all(95 < b < 120 for b in blue)


def _hsv(pic, x0, y0, x1, y1):
    c = pic[round(y0):round(y1), round(x0):round(x1)]
    return np.median(cv2.cvtColor(c, cv2.COLOR_BGR2HSV).reshape(-1, 3), axis=0)


def _hue(pic, x, y):
    """green or yellow, the two colours of the plates, sampled at the upper left of a badge."""
    h, s, v = _hsv(pic, x - 17, y - 16, x - 10, y - 10) if (x, y) in BADGES.values() else _hsv(pic, x - 3, y - 2, x + 3, y + 2)
    if v < 180 or s < 90:
        return None
    return "yellow" if 26 <= h <= 34 and s > 200 else "green" if 42 <= h <= 62 else None


def _clock(pic, x, y) -> bool:
    """A white ring around a dark middle."""
    g = pic[y - 32:y + 40, x - 34:x + 35].min(2)
    yy, xx = np.mgrid[:g.shape[0], :g.shape[1]]
    best = 0.0
    for cy, a in ((30, 25), (33, 22.5)):          # mine is a little larger
        r = np.hypot(yy - cy, xx - 34)
        best = max(best, float((g[(r > a) & (r < a + 2)] > 170).mean()))
    return best > 0.75


def _icon(pic, x, y) -> float:
    """How much there is of the white card of a number plate; its plate is dark on the side of the number."""
    gap = pic[y:y + 13, x - 5:x - 2] if x < 400 else pic[y:y + 13, x + 17:x + 20]
    return float((pic[y:y + 13, x:x + 10].min(2) > 190).mean()) if np.median(gap) < 95 else 0.0


@lru_cache(maxsize=2)
def _pass_text(side: bool):
    """「放弃」 as it stands on the table; the one of the other two is a little smaller."""
    name = "ddz_pass_side.png" if side else "ddz_pass.png"
    return cv2.imdecode(np.fromfile(Path(__file__).resolve().parents[1] / "assets" / name, np.uint8), cv2.IMREAD_GRAYSCALE)
