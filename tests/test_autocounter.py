"""Regression tests for the autonomous screen-reading card counter."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".deps"))
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from autocounter.tracker import AutoCounter, cards_text
from autocounter.vendor.wb.ddz.rules import cards, counts, sub
from autocounter.worker import TableReader
from autocounter.overlay import overlay_overlaps_reading_area, overlay_rect
from autocounter.start_banner import looks_like_start_banner, start_banner_bounds

FIXTURES = Path(__file__).resolve().parent / "fixtures"
USER_SHOT = ROOT / "reference" / "scene.jpg"
START_SHOT = ROOT / "reference" / "start-banner.jpg"
NAMES = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2", "小王", "大王")
REQUIRED_SHOTS = ("00276.jpg", "00342.jpg", "01052.jpg", "02496.jpg", "03089.jpg", "live-chosen-8.jpg")
SCREENSHOTS_AVAILABLE = USER_SHOT.exists() and all((FIXTURES / name).exists() for name in REQUIRED_SHOTS)


def read_image(path: Path):
    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError(f"cannot read {path}")
    return image


@unittest.skipUnless(
    SCREENSHOTS_AVAILABLE,
    "游戏对局截图不随源码仓库提供；从 Release 下载完整软件包后再运行需要截图的测试。",
)
class AutonomousCounterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = TableReader()

    def look(self, name: str):
        view = self.reader.read(read_image(FIXTURES / name))
        if view is None:
            self.fail(f"no table read from fixture {name}")
        return view

    def user_view(self):
        self.reader.reset_seen()
        view = self.reader.read(read_image(USER_SHOT))
        if view is None:
            self.fail("no table read from supplied 16:10 screenshot")
        return view

    @staticmethod
    def feed(counter: AutoCounter, view, times: int = 3):
        snapshot = None
        for _ in range(times):
            snapshot = counter.update(view)
        return snapshot

    def test_user_16_10_screenshot_is_read_end_to_end(self):
        """The exact image supplied by the user: identity, bottom, hand and counts."""
        view = self.user_view()
        self.assertEqual(view.landlord, 0)
        self.assertEqual(view.left, {0: 20, 1: 17, 2: 17})
        self.assertEqual(cards_text(view.bottom), "小王 · 2 · J")

        counter = AutoCounter()
        snapshot = self.feed(counter, view)
        self.assertTrue(snapshot.book_ready)
        self.assertEqual(snapshot.stage, "playing")
        self.assertEqual(snapshot.landlord, 0)
        self.assertEqual(snapshot.my_role, 0)
        self.assertEqual(snapshot.roles, ("地主", "农民", "农民"))
        self.assertEqual(snapshot.seat_counts, (20, 17, 17))
        self.assertEqual(snapshot.hand_count, 20)
        self.assertEqual(snapshot.outside_total, 34)
        self.assertEqual(snapshot.played_total, 0)
        self.assertEqual(snapshot.bottom_total, 3)
        expected_hand = {
            "3": 2, "4": 1, "5": 2, "6": 1, "7": 0, "8": 1, "9": 2, "10": 0,
            "J": 3, "Q": 1, "K": 2, "A": 2, "2": 2, "小王": 1, "大王": 0,
        }
        self.assertEqual(snapshot.hand, expected_hand)
        self.assertEqual(snapshot.bottom["J"], 1)
        self.assertEqual(snapshot.bottom["2"], 1)
        self.assertEqual(snapshot.bottom["小王"], 1)
        self.assertEqual(snapshot.outside["小王"], 0, "my only small joker means none outside")
        self.assertEqual(snapshot.outside["大王"], 1)
        self.assertEqual(snapshot.outside["2"], 2)
        self.assertEqual(sum(snapshot.outside.values()), 34)
        self.assertEqual(snapshot.history, [])
        self.assertEqual(snapshot.notes, [])
        self.assertEqual(snapshot.warnings, [])

    def test_16_9_live_sequence_opens_when_landlord_is_decided(self):
        """00276 (bidding) → 00342 (right player is landlord and has played 4)."""
        counter = AutoCounter()
        bidding = self.feed(counter, self.look("00276.jpg"))
        self.assertEqual(bidding.stage, "bidding")
        self.assertFalse(bidding.book_ready)
        self.assertIsNone(bidding.landlord)
        self.assertEqual(bidding.seat_counts, (17, 17, 17))
        self.assertEqual(bidding.hand_count, 17)
        self.assertEqual(bidding.bottom_total, 0)
        self.assertEqual(bidding.history_len, 0)

        playing = self.feed(counter, self.look("00342.jpg"))
        self.assertTrue(playing.book_ready)
        self.assertEqual(playing.stage, "playing")
        self.assertEqual(playing.landlord, 2)
        self.assertEqual(playing.my_role, 1)
        self.assertEqual(playing.roles, ("农民", "农民", "地主"))
        self.assertEqual(playing.seat_counts, (17, 17, 19))
        self.assertEqual(playing.hand_count, 17)
        self.assertEqual(playing.outside_total, 36)
        self.assertEqual(playing.played_total, 1)
        self.assertEqual(playing.bottom_total, 3)
        self.assertEqual(playing.bottom["4"], 1)
        self.assertEqual(playing.bottom["J"], 1)
        self.assertEqual(playing.bottom["A"], 1)
        self.assertEqual(playing.history_len, 1)
        first = playing.history[0]
        self.assertEqual(first["seat"], 2)
        self.assertEqual(first["seat_label"], "右家")
        self.assertEqual(first["text"], "4")
        self.assertFalse(first["pass"])
        self.assertEqual(playing.last_plays[2]["text"], "4")
        self.assertEqual(playing.outside["4"], 2, "3 cards were outside before landlord played one 4")
        self.assertEqual(playing.notes, [])
        self.assertEqual(playing.warnings, [])

    def test_landlord_badge_starts_on_first_frame_with_landlord_or_farmer(self):
        """No waiting for two identical count frames: the role badge is the start signal."""
        landlord_view = self.user_view()
        landlord_counter = AutoCounter()
        started = landlord_counter.update(landlord_view)  # one single frame
        self.assertTrue(started.book_ready)
        self.assertEqual(started.stage, "playing")
        self.assertEqual(started.landlord, 0)
        self.assertEqual(started.my_role, 0)
        self.assertEqual(started.outside_total, 34)

        reader = TableReader()
        reader.reset_seen()
        farmer_view = reader.read(read_image(FIXTURES / "00342.jpg"))
        farmer_counter = AutoCounter()
        started_farmer = farmer_counter.update(farmer_view)  # one frame, first play already on screen
        self.assertTrue(started_farmer.book_ready)
        self.assertEqual(started_farmer.landlord, 2)
        self.assertEqual(started_farmer.my_role, 1)
        self.assertEqual(started_farmer.history_len, 1)
        self.assertEqual(started_farmer.history[0]["seat_label"], "右家")
        self.assertEqual(started_farmer.history[0]["text"], "4")

    def test_landlord_can_be_inferred_from_a_20_card_starting_hand(self):
        """If the badge is not read on that frame, 17/17/20 starting hands identify the landlord."""
        view = self.user_view()
        view.landlord = None
        counter = AutoCounter()
        snapshot = counter.update(view)
        self.assertTrue(snapshot.book_ready)
        self.assertEqual(snapshot.landlord, 0)
        self.assertEqual(snapshot.my_role, 0)
        self.assertIn("地主标志未读清，按起手牌数推断", snapshot.notes)

    def test_badge_flicker_after_opening_does_not_drop_the_book(self):
        view = self.user_view()
        counter = AutoCounter()
        self.assertTrue(counter.update(view).book_ready)
        flicker = copy.deepcopy(counter.view)
        flicker.landlord = None
        snapshot = counter.update(flicker)
        self.assertTrue(snapshot.book_ready)
        self.assertEqual(snapshot.stage, "playing")
        self.assertEqual(snapshot.landlord, 0)
        self.assertEqual(snapshot.my_role, 0)

    def test_mid_game_start_does_not_invent_a_ledger(self):
        """A frame from the middle of a deal cannot recover earlier plays, so it waits."""
        view = self.look("01052.jpg")
        self.assertEqual(view.landlord, 2)
        self.assertEqual(view.left, {0: 11, 1: 15, 2: 12})
        counter = AutoCounter()
        snapshot = self.feed(counter, view)
        self.assertEqual(snapshot.stage, "starting")
        self.assertFalse(snapshot.book_ready)
        self.assertEqual(snapshot.history_len, 0)
        self.assertEqual(snapshot.played_total, 0)
        self.assertEqual(snapshot.outside_total, 0)
        self.assertEqual(snapshot.landlord, 2)
        self.assertEqual(snapshot.my_role, 1)
        self.assertEqual(snapshot.hand_count, 11)
        self.assertIn("下一局", snapshot.detail)

    def test_real_16_9_frames_cover_passes_jokers_multi_card_plays_and_chosen_cards(self):
        midgame = self.look("01052.jpg")
        self.assertEqual(cards_text(midgame.plays[1]), "不出")
        self.assertEqual(cards_text(midgame.plays[2]), "8×3 · 6")

        five = self.look("03089.jpg")
        self.assertEqual(cards_text(five.plays[2]), "10×2 · 9×3")

        # A player's pass is represented as a string token, not as zero counts.
        passes = self.look("02496.jpg")
        self.assertEqual(passes.plays[1], cards("J 10 10 10"))
        self.assertEqual(passes.plays[2], "pass")

        chosen = self.look("live-chosen-8.jpg")
        self.assertEqual(len(chosen.hand), 20)
        self.assertEqual(sum(1 for card in chosen.hand if card.up), 8)
        self.assertEqual(chosen.left[0], 20)
        self.assertEqual(chosen.landlord, 0)

    def test_snapshot_updates_after_my_play_left_play_pass_and_next_lead(self):
        """Simulated views with real glyph-recognized initial frame and Watch logic."""
        base = self.user_view()
        counter = AutoCounter()
        opened = self.feed(counter, base)
        self.assertEqual(opened.history_len, 0)
        my_full = base.cards

        def make_view(left, plays, turn, my_remaining):
            view = copy.deepcopy(base)
            view.left = left
            view.plays = plays
            view.turn = turn
            view.hand = [
                type(base.hand[0])(rank, 0.5, 0.72, False)
                for rank in range(15)
                for _ in range(my_remaining[rank])
            ]
            return view

        # 1) I lead a pair of 3s.  My own cards do not reduce the outside pool.
        my_after_pair3 = sub(my_full, cards("3 3"))
        s1 = self.feed(counter, make_view({0: 18, 1: 17, 2: 17}, {0: cards("3 3"), 1: None, 2: None}, 1, my_after_pair3), 3)
        self.assertEqual(s1.seat_counts, (18, 17, 17))
        self.assertEqual(s1.outside_total, 34)
        self.assertEqual(s1.hand_count, 18)
        self.assertEqual(s1.played_total, 2)
        self.assertEqual([(x["seat_label"], x["text"]) for x in s1.history], [("我", "3×2")])
        self.assertEqual(s1.turn, 1)

        # 2) Left answers with a pair of 4s.  It leaves the outside pool.
        s2 = self.feed(counter, make_view({0: 18, 1: 15, 2: 17}, {0: cards("3 3"), 1: cards("4 4"), 2: None}, 2, my_after_pair3), 3)
        self.assertEqual(s2.seat_counts, (18, 15, 17))
        self.assertEqual(s2.outside_total, 32)
        self.assertEqual(s2.hand_count, 18)
        self.assertEqual(s2.played_total, 4)
        self.assertEqual(s2.outside["4"], 1)
        self.assertEqual(s2.last_plays[1]["text"], "4×2")
        self.assertEqual([(x["seat_label"], x["text"]) for x in s2.history], [("我", "3×2"), ("左家", "4×2")])

        # 3) Right passes.  This is recorded in the log but changes no card counts.
        s3 = self.feed(counter, make_view({0: 18, 1: 15, 2: 17}, {0: cards("3 3"), 1: cards("4 4"), 2: "pass"}, 0, my_after_pair3), 3)
        self.assertEqual(s3.history_len, 3)
        self.assertEqual(s3.history[-1]["text"], "不出")
        self.assertTrue(s3.history[-1]["pass"])
        self.assertEqual(s3.turn, 0)
        self.assertEqual(s3.outside_total, 32)
        self.assertEqual(s3.played_total, 4)
        self.assertEqual(s3.last_plays[2], {"kind": "pass", "text": "不出"})

        # 4) I beat the pair of 4s with a pair of 5s.
        my_after_pair5 = sub(my_after_pair3, cards("5 5"))
        s4 = self.feed(counter, make_view({0: 16, 1: 15, 2: 17}, {0: cards("5 5"), 1: cards("4 4"), 2: "pass"}, 1, my_after_pair5), 3)
        self.assertEqual(s4.seat_counts, (16, 15, 17))
        self.assertEqual(s4.outside_total, 32)
        self.assertEqual(s4.hand_count, 16)
        self.assertEqual(s4.played_total, 6)
        self.assertEqual(s4.history_len, 4)
        self.assertEqual(s4.history[-1]["text"], "5×2")
        self.assertEqual(s4.last_plays[0]["text"], "5×2")
        self.assertEqual(s4.outside["5"], 2, "my own pair of 5s does not change the outside pool")
        self.assertEqual(s4.played["5"], 2)
        self.assertEqual(s4.notes, [])
        self.assertEqual(s4.warnings, [])

    def test_finished_book_reports_winner_and_side(self):
        counter = AutoCounter()
        self.feed(counter, self.user_view())
        book = counter.watch.book
        # Structural check of the terminal snapshot: landlord (my role 0) has no cards.
        book.log.append(tuple(book.hand))
        snapshot = counter.snapshot()
        self.assertEqual(snapshot.stage, "finished")
        self.assertEqual(snapshot.winner, "landlord")
        self.assertEqual(snapshot.winner_seat, 0)
        self.assertEqual(snapshot.headline, "地主获胜")
        self.assertEqual(snapshot.hand_count, 0)
        self.assertIn("已出完手牌", snapshot.detail)

    def test_floating_hud_footprint_does_not_change_recognized_frames(self):
        """The top-right HUD must sit outside every ROI the reader uses."""
        reader = TableReader()
        for path in [USER_SHOT, *[FIXTURES / name for name in REQUIRED_SHOTS]]:
            original = read_image(path)
            height, width = original.shape[:2]
            reader.reset_seen()
            before = reader.read(original)
            self.assertIsNotNone(before, f"{path.name}: baseline failed")
            x, y, w, h = overlay_rect(0, 0, width, height)
            for label, pos in (("default", (x, y)), ("top-left", (0, 0))):
                marked = original.copy()
                # A vivid block is deliberately harsher than the real dark HUD.
                marked[pos[1]:pos[1] + h, pos[0]:pos[0] + w] = (30, 245, 190)
                reader.reset_seen()
                after = reader.read(marked)
                self.assertIsNotNone(after, f"{path.name}: {label} HUD footprint broke table detection")
                self.assertEqual(before, after, f"{path.name}: {label} HUD footprint changed recognition")


class RecordingCompatibilityTests(unittest.TestCase):
    """v1.0.2 guard: topmost HUD must not block Windows screen recording."""

    def test_production_code_does_not_opt_out_of_screen_capture(self):
        sources = "\n".join(
            (ROOT / "autocounter" / name).read_text(encoding="utf-8")
            for name in ("capture.py", "gui.py", "worker.py", "overlay.py")
        )
        self.assertNotIn("SetWindowDisplayAffinity", sources)
        self.assertNotIn("WDA_EXCLUDEFROMCAPTURE", sources)

    def test_floating_hud_is_topmost_without_window_capture_exclusion(self):
        source = (ROOT / "autocounter" / "overlay.py").read_text(encoding="utf-8")
        self.assertIn('win.attributes("-topmost", True)', source)
        self.assertNotIn("SetWindowDisplayAffinity", source)


@unittest.skipUnless(START_SHOT.exists(), "start-banner screenshot is not in the source repository")
class StartBannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = read_image(START_SHOT)

    def test_start_banner_is_detected_while_the_table_is_dimmed(self):
        bounds = start_banner_bounds(self.image)
        self.assertIsNotNone(bounds)
        y0, y1 = bounds
        self.assertGreater(y1 - y0, self.image.shape[0] * 0.08)
        self.assertTrue(looks_like_start_banner(self.image))
        reader = TableReader()
        reader.reset_seen()
        self.assertIsNone(reader.read(self.image), "the dimmed banner frame should need the banner signal")

    def test_other_table_screens_do_not_look_like_the_start_banner(self):
        paths = [USER_SHOT, *[FIXTURES / name for name in REQUIRED_SHOTS]]
        for path in paths:
            if path.exists():
                self.assertFalse(looks_like_start_banner(read_image(path)), path.name)

    def test_after_the_banner_disappears_the_start_frame_opens_the_ledger(self):
        y0, y1 = start_banner_bounds(self.image)
        # The real game restores full brightness when the splash fades.  The
        # supplied screenshot was taken while the dimmer was active, so undo
        # that dimming and remove the banner band to emulate the next frame.
        restored = cv2.convertScaleAbs(self.image, alpha=2.2, beta=0)
        restored[y0:y1] = 0
        reader = TableReader()
        reader.reset_seen()
        view = reader.read(restored)
        self.assertIsNotNone(view)
        self.assertIsNone(view.landlord)
        self.assertEqual(view.left, {0: 20, 1: 17, 2: 17})
        self.assertEqual(sum(view.cards), 20)
        self.assertIsNotNone(view.bottom)
        counter = AutoCounter()
        snapshot = counter.update(view)
        self.assertTrue(snapshot.book_ready)
        self.assertEqual(snapshot.stage, "playing")
        self.assertEqual(snapshot.landlord, 0)
        self.assertEqual(snapshot.my_role, 0)
        self.assertEqual(snapshot.outside_total, 34)
        self.assertEqual(snapshot.hand_count, 20)


class OverlayPlacementTests(unittest.TestCase):
    def test_default_hud_positions_are_outside_reading_areas(self):
        for width, height in ((1280, 720), (1280, 800), (960, 600), (2560, 1600)):
            x, y, w, h = overlay_rect(0, 0, width, height)
            self.assertFalse(
                overlay_overlaps_reading_area(x, y, w, h, 0, 0, width, height),
                f"{width}x{height}: default HUD overlaps a recognised region",
            )

    def test_drag_onto_cards_or_counts_is_treated_as_unsafe(self):
        for x, y in ((350, 400), (600, 80), (900, 300), (50, 300)):
            self.assertTrue(
                overlay_overlaps_reading_area(x, y, 460, 124, 0, 0, 1280, 800),
                f"position ({x}, {y}) should be unsafe",
            )

    def test_top_side_slots_and_places_outside_the_game_are_allowed(self):
        self.assertFalse(overlay_overlaps_reading_area(10, 10, 460, 124, 0, 0, 1280, 800))
        self.assertFalse(overlay_overlaps_reading_area(10, 1000, 460, 124, 0, 0, 1280, 800))
        self.assertFalse(overlay_overlaps_reading_area(-500, 100, 460, 124, 0, 0, 1280, 800))
        # Small adjustments inside the top-right safe band stay allowed.
        self.assertFalse(overlay_overlaps_reading_area(815, 60, 460, 124, 0, 0, 1280, 800))


if __name__ == "__main__":
    unittest.main()
