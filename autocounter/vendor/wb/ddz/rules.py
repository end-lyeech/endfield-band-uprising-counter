"""Rules of 环带斗牌, which are those of Dou Dizhu: kinds of plays, what beats what, and every legal play of a hand.

Cards have no suit here. A hand or a play is a tuple of 15 counts, for 3 4 5 6 7 8 9 10 J Q K A 2, black joker, red joker.
"""
from __future__ import annotations

from functools import lru_cache
from itertools import combinations
from typing import NamedTuple

NAMES = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2", "小王", "大王")
N, TWO, BLACK, RED = 15, 12, 13, 14
DECK = (4,) * 13 + (1, 1)
NONE = (0,) * N
ROCKET = (0,) * 13 + (1, 1)
LANDLORD, DOWN, UP = 0, 1, 2       # roles in the order of play; DOWN plays after the landlord, UP before


class Kind(NamedTuple):
    name: str      # see KINDS
    rank: int      # rank of the main cards; the lowest one of a chain
    length: int    # ranks in the chain, 1 for the others


KINDS = ("pass", "single", "pair", "trio", "bomb", "rocket", "trio+1", "trio+2", "straight", "pairs", "plane", "plane+1",
         "plane+2", "four+2", "four+4", "odd")
CHINESE = {"pass": "不出", "single": "单牌", "pair": "对子", "trio": "三张", "bomb": "炸弹", "rocket": "王炸", "trio+1": "三带一",
           "trio+2": "三带一对", "straight": "顺子", "pairs": "连对", "plane": "飞机", "plane+1": "飞机带单", "plane+2": "飞机带对",
           "four+2": "四带两张", "four+4": "四带两对", "odd": "?"}


def cards(text: str) -> tuple:
    """'3 3 10 J 小王' -> counts."""
    return counts(NAMES.index(t) for t in text.split())


def counts(ranks) -> tuple:
    c = [0] * N
    for r in ranks:
        c[r] += 1
    return tuple(c)


def ranks(mv) -> list:
    return [r for r in range(N) for _ in range(mv[r])]


def show(mv, sep=" ") -> str:
    """Highest card first, as the game lays a hand out."""
    return sep.join(NAMES[r] for r in reversed(ranks(mv))) or "不出"


def add(a, b) -> tuple:
    return tuple(x + y for x, y in zip(a, b))


def sub(a, b) -> tuple:
    return tuple(x - y for x, y in zip(a, b))


def holds(hand, mv) -> bool:
    return all(h >= m for h, m in zip(hand, mv))


def _run(rs) -> bool:
    return bool(rs) and rs[-1] < TWO and rs[-1] - rs[0] == len(rs) - 1


@lru_cache(maxsize=65536)
def kind(mv) -> Kind:
    """What a play is; "odd" when it is none of the kinds of the game."""
    n = sum(mv)
    by = {k: [r for r in range(N) if mv[r] == k] for k in (1, 2, 3, 4)}
    one, two, three, four = by[1], by[2], by[3], by[4]
    if n == 0:
        return Kind("pass", 0, 0)
    if n == 1:
        return Kind("single", one[0], 1)
    if n == 2:
        return Kind("pair", two[0], 1) if two else Kind("rocket", BLACK, 1) if mv == ROCKET else Kind("odd", 0, 0)
    if n == 3 and three:
        return Kind("trio", three[0], 1)
    if n == 4 and four:
        return Kind("bomb", four[0], 1)
    if n == 4 and three:
        return Kind("trio+1", three[0], 1)
    if n == 5 and three and two:
        return Kind("trio+2", three[0], 1)
    if n >= 5 and len(one) == n and _run(one):
        return Kind("straight", one[0], n)
    if len(two) >= 3 and 2 * len(two) == n and _run(two):
        return Kind("pairs", two[0], len(two))
    if n == 6 and four:
        return Kind("four+2", four[0], 1)
    if n == 8 and four and 4 * len(four) + 2 * len(two) == n:
        return Kind("four+4", four[-1], 1)
    if len(three) >= 2 and not four:
        k = len(three)
        if _run(three) and 3 * k == n:
            return Kind("plane", three[0], k)
        if _run(three) and 4 * k == n:
            return Kind("plane+1", three[0], k)
        if _run(three) and 5 * k == n and not one:
            return Kind("plane+2", three[0], k)
        if k == 4 and n == 12:                   # three trios in a row, and the fourth one is their three single cards
            for part in (three[1:], three[:-1]):
                if _run(part):
                    return Kind("plane+1", part[0], 3)
    return Kind("odd", 0, 0)


def beats(mv, rival) -> bool:
    """May mv be played on rival? An empty rival means that mv is led."""
    a, b = kind(mv), kind(rival)
    if a.name in ("pass", "odd"):
        return False
    if b.name == "pass" or a.name == "rocket":
        return True
    if b.name == "rocket":
        return False
    if a.name == "bomb":
        return b.name != "bomb" or a.rank > b.rank
    return a.name == b.name and a.length == b.length and a.rank > b.rank and sum(mv) == sum(rival)


def _put(*parts) -> tuple:
    c = [0] * N
    for r, k in parts:
        c[r] += k
    return tuple(c)


def _singles(hand, k, out):
    """Every way to take k single cards from hand, equal ones allowed (a plane may carry a pair as two single cards)."""
    def go(r, left, got):
        if left == 0:
            out.append(tuple(got))
            return
        if r == N:
            return
        for take in range(min(hand[r], left) + 1):
            got[r] = take
            go(r + 1, left - take, got)
        got[r] = 0
    go(0, k, [0] * N)


@lru_cache(maxsize=4096)
def leads(hand) -> tuple:
    """Every play a hand can lead."""
    out = []
    for r in range(N):
        for k in range(1, min(hand[r], 4) + 1):
            out.append(_put((r, k)))
    if hand[BLACK] and hand[RED]:
        out.append(ROCKET)
    for k, least, name in ((1, 5, "straight"), (2, 3, "pairs")):
        for a in range(TWO):
            b = a
            while b < TWO and hand[b] >= k:
                b += 1
                if b - a >= least:
                    out.append(_put(*((r, k) for r in range(a, b))))
    for r in range(TWO + 1):
        if hand[r] >= 3:
            out += [_put((r, 3), (q, 1)) for q in range(N) if q != r and hand[q]]
            out += [_put((r, 3), (q, 2)) for q in range(TWO + 1) if q != r and hand[q] >= 2]
        if hand[r] == 4:       # 「并带两张不同的单牌」: a pair is not two different single cards
            out += [_put((r, 4), (p, 1), (q, 1)) for p, q in combinations([q for q in range(N) if q != r and hand[q]], 2)]
            out += [_put((r, 4), (p, 2), (q, 2)) for p, q in combinations([q for q in range(TWO + 1) if q != r and hand[q] >= 2], 2)]
    for a in range(TWO):
        b = a
        while b < TWO and hand[b] >= 3:
            b += 1
            k = b - a
            if k < 2:
                continue
            body = _put(*((r, 3) for r in range(a, b)))
            out.append(body)
            rest = tuple(0 if a <= r < b else hand[r] for r in range(N))
            if sum(hand) >= 4 * k:
                wings = []
                _singles(rest, k, wings)
                out += [add(body, w) for w in wings]
            if sum(hand) >= 5 * k:
                pairs = [r for r in range(TWO + 1) if rest[r] >= 2]
                out += [add(body, _put(*((r, 2) for r in w))) for w in combinations(pairs, k)]
    # What a play is read as decides what beats it, so one with another reading is left out.
    return tuple(dict.fromkeys(m for m in out if kind(m).name != "odd"))


def legal(hand, rival=NONE) -> list:
    """Every play of the hand on rival; the empty one, a pass, only when there is something on the table."""
    if not sum(rival):
        return list(leads(hand))
    return [NONE] + [m for m in leads(hand) if beats(m, rival)]
