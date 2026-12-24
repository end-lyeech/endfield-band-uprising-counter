"""Reads the game's own digits and card ranks. A small network trained on frames of this game only (scripts/train_glyphs.py),
because general OCR adds a dot or a 1 now and then, and one wrong card makes a whole deck useless.

Every picture is brought to 1280x720 first: that is the size of the recordings it was trained on, whatever the screen is."""
from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np

ALPHABET = "0123456789AJQK"           # class 0 is "nothing here"
HEIGHT, WIDTH, LONG = 32, 128, 512    # a number or one rank; the row of ranks of a whole hand
STEP = 4                              # pixels of the strip per output column
W, H = 1280, 720
ROW = (0.5, 0.7065, 0.44, 0.058)      # the ranks of my cards on the table
ROW_CARDS, HAND_CARDS = 8, 15         # from the ninth card on a second row lies over the first
MODEL = Path(__file__).parent / "assets" / "glyphs.onnx"
RANKS = {"A": 1, "J": 11, "Q": 12, "K": 13, **{str(i): i for i in range(2, 11)}}


def small(img) -> np.ndarray:
    return img if img.shape[:2] == (H, W) else cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)


def strip(img720, box, width=WIDTH) -> np.ndarray:
    """box: (cx, cy, w, h), parts of the picture. The height is stretched to HEIGHT, the width follows and is filled up."""
    cx, cy, w, h = box
    x0, y0 = (cx - w / 2) * W, (cy - h / 2) * H
    k = min(HEIGHT / (h * H), width / (w * W))
    m = np.float32([[k, 0, -x0 * k], [0, k, -y0 * k]])
    out = cv2.warpAffine(img720, m, (int(round(w * W * k)), HEIGHT), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.copyMakeBorder(out, 0, 0, 0, width - out.shape[1], cv2.BORDER_CONSTANT) if out.shape[1] < width else out[:, :width]


def rank_box(x, y, h):
    """x, y, h: left, top and height of the rank of a card, in pixels of the small picture."""
    return (x + 0.45 * h) / W, (y + 0.5 * h) / H, 1.2 * h / W, 1.15 * h / H


def hand_place(n: int, i: int) -> tuple[float, float, float]:
    """Where the rank of card i of a hand of n is. Up to four cards keep their distance, more share the same width."""
    if n <= ROW_CARDS:
        step = min(0.0803, 0.2686 / max(1, n - 1))
        return (0.4695 + (i - (n - 1) / 2) * step) * W, 0.703 * H, 34
    if i < ROW_CARDS:                 # the full row moves up a little
        return hand_place(ROW_CARDS, i)[0], 0.679 * H, 34
    return (0.4695 + (i - ROW_CARDS - (n - ROW_CARDS - 1) / 2) * 0.0395) * W, 0.7236 * H, 34


def chance(q, codes) -> float:
    """The probability of a text (as codes of the network), over all the places its characters can stand at. q: (time, code)."""
    c = np.zeros(2 * len(codes) + 1, int)
    c[1::2] = codes
    skip = np.zeros(len(c), bool)               # a character may follow another one at once, but not the same one
    skip[3::2] = c[3::2] != c[1:-2:2]
    a = np.zeros(len(c))
    a[:2] = q[0, c[:2]]
    for x in q[1:, c]:
        b = a.copy()
        b[1:] += a[:-1]
        b[2:] += a[:-2] * skip[2:]
        a = b * x
    return float(a[-2:].sum())


def decode(logits) -> list[tuple[str, float, list[float]]]:
    """(text, its probability, column of every character) for each strip."""
    e = np.exp(logits - logits.max(-1, keepdims=True))
    p = e / e.sum(-1, keepdims=True)
    out = []
    for q in p:
        best, text, at, last = q.argmax(-1), "", [], 0
        for t, c in enumerate(best):
            if c and c != last:
                text += ALPHABET[c - 1]
                at.append(t)
            last = c
        out.append((text, chance(q, [ALPHABET.index(c) + 1 for c in text]), at))
    return out


def options():
    """onnxruntime's threads wait for work by spinning, which was 60% of the CPU time of a frame and made it no faster."""
    import onnxruntime as ort
    o = ort.SessionOptions()
    for pool in ("intra", "inter"):
        o.add_session_config_entry(f"session.{pool}_op.allow_spinning", "0")
    return o


class Glyphs:
    def __init__(self, path=MODEL, threads=2):
        import onnxruntime as ort
        o = options()
        o.intra_op_num_threads, o.inter_op_num_threads = threads, 1
        self.net = ort.InferenceSession(str(path), o, providers=["CPUExecutionProvider"])

    def strips(self, strips):
        x = np.stack(strips).astype(np.float32).transpose(0, 3, 1, 2) / 127.5 - 1
        return decode(self.net.run(None, {"x": x})[0])

    def read(self, img, boxes, sure=0.0) -> list[str | None]:
        """What stands in each box; "" for nothing, None where the network is not sure."""
        img = small(img)
        return [t if p >= sure else None for t, p, _ in self.strips([strip(img, b) for b in boxes])] if boxes else []


def number(text) -> int | None:
    return int(text) if text and re.fullmatch(r"\d{1,3}", text) else None


def rank(text) -> int | None:
    return RANKS.get(text or "")


def ranks(text) -> list[int] | None:
    """The ranks of a row of cards. A 1 is only ever the start of a 10."""
    parts = re.findall(r"10|[2-9AJQK]", text)
    return [RANKS[p] for p in parts] if "".join(parts) == text else None
