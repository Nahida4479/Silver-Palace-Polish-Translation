import itertools
import os
import queue
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import subtitles, window_capture
from common.dialogue import key


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.blank = Mock()
        self.reader = subtitles.Reader(None, Mock(), Mock(), self.blank)
        self.reader.game.window = self.reader.active_window = 17
        self.rect = (30, 70, 180, 90)

    @patch("sys.platform", "linux")
    @patch.object(window_capture, "Portal")
    @patch.object(window_capture, "Composite")
    def test_overlay_stays_visible_and_connection_is_reused(self, composite, fallback):
        image = np.full((90, 180, 4), 35, dtype=np.uint8)
        composite.return_value.grab.return_value = image
        self.reader.showing = True
        for _ in range(3):
            frame, origin = self.reader.grab(None, self.rect)
            self.assertIs(frame, image)
            self.assertEqual(origin, (55, 128))
            composite.return_value.grab.assert_called_with(129, 32, 25, 58)
        composite.assert_called_once_with(17)
        self.reader.close_capture()
        composite.return_value.close.assert_called_once()
        fallback.assert_not_called()
        self.blank.assert_not_called()

    @patch("sys.platform", "linux")
    @patch.object(window_capture, "Portal")
    @patch.object(window_capture, "Composite")
    def test_black_frame_and_focus_change(self, composite, fallback):
        frame = np.zeros((90, 180, 4), dtype=np.uint8)
        frame[:, :, 3] = 255
        composite.return_value.grab.return_value = frame
        for _ in range(4):
            self.assertIs(self.reader.grab(None, self.rect)[0], frame)
        fallback.assert_not_called()
        composite.assert_called_once()
        self.blank.assert_not_called()

    @patch("sys.platform", "linux")
    @patch.object(window_capture, "Portal")
    @patch.object(window_capture, "Composite", side_effect=OSError("X11"))
    def test_repeated_failure_opens_one_stream(self, composite, portal):
        r = self.reader
        r.game.poll = Mock(side_effect=[self.rect, self.rect, False])
        portal.return_value.grab.return_value = np.ones((32,129,4), dtype=np.uint8)
        self.assertIsNone(r.grab(None, self.rect))
        self.assertIsNone(r.grab(None, self.rect))
        for _ in range(2):
            self.assertEqual(r.grab(None, self.rect)[0].shape, (32,129,4))
        self.assertIsNone(r.grab(None, self.rect))
        portal.assert_called_once_with(17, 180, 90, 25, 58)
        r.close_portal()
        portal.return_value.close.assert_called_once()

    def test_frozen_env_uses_system_libraries(self):
        with patch.object(sys, "frozen", True, create=True), patch.dict(os.environ, {
            "LD_LIBRARY_PATH": "/bundle", "LD_LIBRARY_PATH_ORIG": "/system"
        }):
            self.assertEqual(window_capture.desktop_env()["LD_LIBRARY_PATH"], "/system")
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")

    def test_glyphs_survive_background_changes(self):
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        image[42:60, 45:138:6, :3] = 238
        points = self.reader.glyphs(image, (0,0,180,90,45,42,138,60), 0, 0)
        image[:35] = 255
        self.assertTrue(self.reader.still_visible(image, points))
        image[42:60] = 0
        self.assertFalse(self.reader.still_visible(image, points))

    def test_screen_watch_hides_old_line_without_ocr(self):
        r = self.reader
        text = np.zeros((90, 180, 4), dtype=np.uint8)
        text[42:60, 45:138:6, :3] = 238
        empty = np.zeros_like(text)
        r.points = r.glyphs(text, (0,0,180,90,45,42,138,60), 0, 0)
        r.showing = True
        line = r.points
        for frame in (text, empty, text, empty):
            r.watch(frame)
        r.on_text.assert_not_called()
        self.assertIs(r.points, line)
        r.watch(empty)
        r.on_text.assert_called_once_with([])
        self.assertIsNone(r.points)
        self.assertEqual(r.epoch, 1)
        self.assertTrue(r.retry_ocr.is_set())
        r.watch(empty)
        r.on_text.assert_called_once()

    def test_small_watch_grab_and_text_prefilter(self):
        r = self.reader
        text = np.zeros((90, 180, 4), dtype=np.uint8)
        text[42:60, 45:138:6, :3] = 238
        r.points = r.glyphs(text, (0,0,180,90,45,42,138,60), 0, 0)
        r.showing = True
        area = r.watch_area(r.points, text.shape[:2])
        left, top, right, bottom = area
        self.assertLess((right-left)*(bottom-top), 180*90 // 2)
        small = text[top:bottom, left:right]
        for _ in range(3):
            r.watch(small, area)
        r.on_text.assert_not_called()
        reference = r.text_pixels(text, r.points)
        self.assertTrue(r.same_text(text, reference))
        moved = text.copy()
        moved[42:60, 48:141:6, :3] = 238
        self.assertFalse(r.same_text(moved, reference))
        self.assertTrue(r.has_text(r.thumb(text)))
        self.assertFalse(r.has_text(r.thumb(np.full_like(text, 90))))
        for _ in range(2):
            r.watch(np.zeros_like(small), area)
        r.on_text.assert_called_once_with([])

    def test_stale_reading_is_dropped_after_screen_changed(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        image[42:60, 45:138:6, :3] = 238
        box = (0,0,180,90,45,42,138,60)
        old = [(("Stara kwestia.", "old", 1), box, 20)]
        new = [(("Nowa kwestia.", "new", 1), box, 20)]
        def read(*args):
            if r.read.call_count == 1:
                r.epoch += 1
                return old
            return new
        r.read = Mock(side_effect=read)
        for _ in range(2):
            r.jobs.put((0, image, (0, 0)))
        r.on_text.side_effect = lambda text: r.stop() if text == new else None
        r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([c.args[0] for c in r.on_text.call_args_list], [new])
        self.assertIsNotNone(r.points)

    def test_quick_lines_replace_each_other_and_vanish_with_the_screen(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        first = np.zeros((90, 180, 4), dtype=np.uint8)
        first[42:60, 45:138:6, :3] = 238
        second = np.zeros_like(first)
        second[42:60, 48:150:5, :3] = 238
        empty = np.zeros_like(first)
        box = (0,0,180,90,45,42,138,60)
        a = [(("Pierwsza.", "first", 1), box, 20)]
        b = [(("Druga.", "second", 1), (*box[:6], 150, 60), 20)]
        shown = []
        r.on_text.side_effect = shown.append
        r.read = Mock(return_value=a)
        r.jobs.put((0, first, (0, 0)))
        r.stopped.wait = Mock(side_effect=lambda t: r.stop() if r.jobs.empty() else None)
        r.ocr_loop()
        self.assertEqual(shown, [a])
        r.stopped.clear()
        for frame in (second, second):
            r.watch(frame)
        self.assertEqual(shown, [a, []])
        r.read = Mock(return_value=b)
        r.jobs.put((0, second, (0, 0)))
        r.ocr_loop()
        self.assertEqual(shown, [a, [], b])
        r.stopped.clear()
        for frame in (empty, empty):
            r.watch(frame)
        self.assertEqual(shown, [a, [], b, []])
        r.read = Mock(return_value=[])
        r.jobs.put((0, empty, (0, 0)))
        r.ocr_loop()
        self.assertEqual(shown, [a, [], b, []])
        r.on_error.assert_not_called()

    def test_one_loop_follows_screen_through_two_quick_lines(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        first = np.zeros((90, 180, 4), dtype=np.uint8)
        first[42:60, 45:138:6, :3] = 238
        second = np.zeros_like(first)
        second[42:60, 48:150:5, :3] = 238
        box = (0,0,180,90,45,42,138,60)
        a = [(("Pierwsza.", "first", 1), box, 20)]
        b = [(("Druga.", "second", 1), (*box[:6], 150, 60), 20)]
        shown = []
        r.on_text.side_effect = shown.append
        frames = iter([(first, a), (second, b), (first, a), (first, a)])
        def read(*args):
            frame, result = current[0]
            return result
        current = [None]
        def next_job():
            try:
                frame, result = next(frames)
            except StopIteration:
                r.stop()
                return
            for _ in range(2):
                r.watch(frame)
            current[0] = (frame, result)
            r.jobs.put((0, frame, (0, 0)))
        r.read = Mock(side_effect=read)
        r.stopped.wait = Mock(side_effect=lambda t: next_job())
        with patch("app.subtitles.time.perf_counter", side_effect=[0, 0, 1, 1, 2, 2, 3, 3, 4, 4]):
            next_job()
            r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual(shown, [a, [], b, [], a, a])

    def test_scene_order_gives_only_certain_next_lines(self):
        pairs = [("First line here.", "Pierwsza."), ("Second line here.", "Druga."),
                 ("Third line here.", "Trzecia."), ("Narration.", "Narracja."),
                 ("Other scene.", "Inna scena."), ("Second line here.", "Druga.")]
        ids = ["c_scenario_a:1000001001", "c_scenario_a:1000001002", "c_scenario_a:1000001003",
               "c_scenario_a:1000001999", "c_scenario_a:1000002001", "c_scenario_a:1000002002"]
        m = subtitles.Matcher(pairs, ids=ids)
        self.assertEqual(m.following[key("First line here.")], key("Second line here."))
        self.assertNotIn(key("Second line here."), m.scene)
        self.assertNotIn(key("Second line here."), m.following)
        self.assertNotIn(key("Third line here."), m.following)
        self.assertEqual(subtitles.Matcher(pairs).following, {})

    def test_next_line_is_shown_when_letters_appear_and_rejected_at_once(self):
        r = self.reader
        r.matcher = subtitles.Matcher(
            [("First line here.", "Pierwsza."), ("Second line here.", "Druga kwestia."),
             ("Third line here.", "Trzecia.")],
            ids=["c_scenario_a:1000001001", "c_scenario_a:1000001002", "c_scenario_a:1000001003"])
        first = key("First line here.")
        r.last = (("Pierwsza.", first, 1), (0, 0, 180, 90, 45, 42, 138, 60), 20)
        r.on_text = Mock()
        r.arm_guess()
        self.assertEqual(r.guess[0], key("Second line here."))
        blank = np.zeros((90, 180, 4), dtype=np.uint8)
        r.try_guess(blank, (0, 0))
        r.on_text.assert_not_called()
        frame = blank.copy()
        frame[44:58, 46:120:4, :3] = 240
        r.try_guess(frame, (0, 0))
        shown = r.on_text.call_args.args[0]
        self.assertEqual(shown[0][0][:2], ("Druga kwestia.", key("Second line here.")))
        self.assertLess(shown[0][0][2], 1, "the bubble reserves the whole expected line, not the letters typed so far")
        self.assertTrue(r.showing)
        self.assertIsNone(r.guess)
        r.judge_guess(key("Second line here."))
        self.assertEqual(r.blocked, set())
        r.guessed = (key("Second line here."), ("c_scenario_a", "1000001"))
        r.judge_guess(key("Third line here."))
        self.assertEqual(r.blocked, {("c_scenario_a", "1000001")})
        r.last = (("Pierwsza.", first, 1), (0, 0, 180, 90, 45, 42, 138, 60), 20)
        r.arm_guess()
        self.assertIsNone(r.guess)

    def test_fragment_of_a_line_is_followed_back_to_the_first_letter_and_stops_at_the_name(self):
        image = np.zeros((60, 1200, 4), dtype=np.uint8)
        image[15:38, 100:330:3, :3] = (215, 190, 120)
        for start in range(350, 1000, 60):
            image[15:38, start:start + 44:2, :3] = 235
        box = (0, 0, 1200, 60, 600, 12, 1000, 40)
        self.assertEqual(subtitles.Reader.line_start(image, box, 0, 0), 350)
        self.assertEqual(subtitles.Reader.line_start(image, (0, 0, 1200, 60, 350, 12, 1000, 40), 0, 0), 350)
        image[15:38, 350:590, :3] = 0
        self.assertEqual(subtitles.Reader.line_start(image, box, 0, 0), 590)

    @staticmethod
    def screen(name):
        from pathlib import Path
        from PIL import Image
        rgb = np.array(Image.open(Path(__file__).parent / "screens" / name).convert("RGB"))
        return np.ascontiguousarray(rgb[..., ::-1])

    def test_answer_options_alone_on_screen_are_read(self):
        r = self.reader
        r.matcher = Mock(choices={"ofcourseyouare": "Oczywiście, że tak."})
        r.choices, r.showing, r.next_choice_scan = (), False, 0.0
        frame = np.zeros((900, 1700, 3), dtype=np.uint8)
        self.assertFalse(r.want_options(frame, 1.0))
        options = self.screen("options_alone.png")
        frame[200:200 + options.shape[0], 300:300 + options.shape[1]] = options
        self.assertTrue(r.want_options(frame, 2.0))
        self.assertFalse(r.want_options(frame, 2.1), "the option scan keeps its own slower pace")
        dialogue = np.zeros((900, 1700, 3), dtype=np.uint8)
        dialogue[700:720, 300:900:3] = 240
        self.assertTrue(r.want_options(dialogue, 5.0))

    def test_speech_starts_after_the_gold_name_on_real_screens(self):
        for name, first_white, row in (("maid_fra.png", 333, (10, 34)), ("maid_his_eyes.png", 371, (10, 36))):
            image = self.screen(name)
            start = subtitles.Reader.name_end(image[row[0]:row[1]], row[1] - row[0])
            self.assertLessEqual(abs(start - first_white), 6, name)
            self.assertLessEqual(start, first_white, name)
            self.assertEqual(subtitles.Reader.name_end(image[:40], 40), start)
            box = (first_white + 40, row[0], 900, row[1])
            for estimate in (first_white - 20, first_white + 35):
                edge = subtitles.Reader.speech_start(image, box, estimate, 0, 0)
                self.assertLessEqual(abs(edge - first_white), 6, f"{name} from {estimate}")

    def test_first_word_after_name_uses_scene_and_avoids_cinematic_retry(self):
        r = self.reader
        previous = "I assume you've information that I do not."
        target = "All in good time. I'm intrigued to hear what these theories of yours might be."
        r.matcher = subtitles.Matcher([(previous, "Wiesz więcej."), (target, "Cóż, w swoim czasie."),
                                       ("All in good time. As I was saying...", "Jak mówiłem…")],
                                      ids=["chapter:1331273008", "chapter:1331273009", "chapter:1000002001"])
        frame = np.zeros((240, 900, 3), dtype=np.uint8)
        frame[100:120, 110:280:3] = (85, 180, 210)
        frame[100:120, 293:322:3] = 235
        engine = Mock(return_value=([([[108,94],[324,94],[324,125],[108,125]], "Edgar | Baron: All")], None))
        self.assertEqual(r.read(engine, frame, 0, 0, (0, 900)), [])
        engine.assert_called_once()
        self.assertTrue(r.pending_speech)
        r.matcher.cursor = r.matcher.pos[key(previous)]
        row, box, _ = r.read(engine, frame, 0, 0, (0, 900))[0]
        self.assertFalse(r.pending_speech)
        self.assertEqual(row.source, key(target))
        self.assertLess(row.fraction, .1)
        self.assertEqual(row.center, 110)
        self.assertTrue(280 < box[0] < 293)

    def test_noisy_speech_prefix_must_be_unique(self):
        line = "A remarkably unusual collection of silver."
        matcher = subtitles.Matcher([(line, "Niezwykła kolekcja srebra.")])
        for prefix in ("A remmarkably unusual", "A remarkab1y unusual", "A remarkbly unusual"):
            with self.subTest(prefix=prefix):
                hit = matcher.find(prefix, early=True, spoken=True)
                self.assertEqual(hit[2:], (key(line), True))
                self.assertIsNone(matcher.find(prefix, early=True))
        matcher = subtitles.Matcher([(line, "Srebro."), ("A remarkably unusual coat.", "Płaszcz.")])
        self.assertIsNone(matcher.find("A remarkab1y unusual", early=True, spoken=True))

    def test_single_word_continuation_completes_speech_after_wrapping(self):
        r = self.reader
        line = "Tell me what these theories of yours might be."
        r.matcher = subtitles.Matcher([(line, "Opowiedz mi o swoich teoriach.")])
        frame = np.zeros((240, 900, 3), dtype=np.uint8)
        rows = [("Edgar | Baron: Tell me what these theories of yours", (80, 90, 820, 120)),
                ("mightbe", (300, 122, 401, 152))]
        frame[96:114, 80:288:3] = (85, 180, 210)
        frame[96:114, 300:820:3] = 235
        row, box, _ = r.match_rows(rows, frame.shape, frame, 0, 0, (0, 900))[0]
        self.assertEqual(row.fraction, 1)
        self.assertEqual(box[7], 152)

    def test_gold_right_of_the_speech_is_not_taken_for_the_name(self):
        image = self.screen("maid_fra.png")
        image[10:34, 700:760] = (60, 150, 220)
        self.assertLessEqual(abs(subtitles.Reader.name_end(image[10:34], 24) - 333), 6)

    def test_guess_on_real_screens_starts_after_the_name_and_is_one_row_high(self):
        for name, first_white, top, stale in (("maid_fra.png", 333, 10, 370), ("maid_his_eyes.png", 371, 10, 499)):
            r = self.reader
            r.on_text = Mock()
            r.showing = False
            source = key("Frankly, that is something I have tried to forget.")
            r.guess = (source, "Szczerze mówiąc...", (stale, 0, 1500, 48, stale + 10, top, 900, top + 52), 18, 15,
                       float("inf"), ("c_scenario_a", "1000001"))
            r.try_guess(self.screen(name), (0, 0))
            row, box, _ = r.on_text.call_args.args[0][0]
            self.assertLessEqual(abs(box[4] - first_white), 6, name)
            self.assertLess(box[0], first_white, name)
            self.assertLessEqual(box[7] - box[5], 30, name)
            self.assertLess(row[2], 1, name)

    def test_guess_starts_at_a_first_letter_that_is_still_fading_in(self):
        r = self.reader
        r.matcher = subtitles.Matcher(
            [("First line here.", "Pierwsza."), ("Hmm?", "Hmm?")],
            ids=["c_scenario_a:1000001001", "c_scenario_a:1000001002"])
        r.last = (("Pierwsza.", key("First line here."), 1), (0, 0, 180, 90, 45, 42, 138, 60), 20)
        r.on_text = Mock()
        r.arm_guess()
        frame = np.zeros((90, 180, 4), dtype=np.uint8)
        frame[44:58, 40:44, :3] = 165
        frame[44:58, 52:70:2, :3] = 240
        r.try_guess(frame, (0, 0))
        box = r.on_text.call_args.args[0][0][1]
        self.assertEqual(box[4], 40)

    def test_too_long_new_line_is_not_guessed_and_options_block_guessing(self):
        r = self.reader
        r.showing = False
        r.matcher = subtitles.Matcher(
            [("A much longer first line of speech.", "Pierwsza."), ("Ok.", "Dobrze.")],
            ids=["c_scenario_a:1000001001", "c_scenario_a:1000001002"])
        r.last = (("Pierwsza.", key("A much longer first line of speech."), 1), (0, 0, 180, 90, 20, 42, 160, 60), 20)
        r.on_text = Mock()
        r.arm_guess()
        frame = np.zeros((90, 180, 4), dtype=np.uint8)
        frame[44:58, 20:170:4, :3] = 240
        r.try_guess(frame, (0, 0))
        r.on_text.assert_not_called()
        r.guess = None
        r.choices_at = subtitles.time.monotonic()
        r.arm_guess()
        self.assertIsNone(r.guess)

    def test_rejected_guess_is_hidden_at_once(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        r.showing = True
        r.guessed = ("secondlinehere", ("c_scenario_a", "1000001"))
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        r.read = Mock(return_value=[])
        r.jobs.put((0, image, (0, 0)))
        r.jobs.put((0, image, (0, 0)))
        r.on_text.side_effect = lambda text: r.stop()
        with patch("app.subtitles.time.monotonic", side_effect=[0, 1.2, 1.2, 1.2]):
            r.ocr_loop()
        self.assertEqual(r.on_text.call_args.args[0], subtitles.HIDE_NOW)
        self.assertEqual(r.blocked, {("c_scenario_a", "1000001")})

    def test_dialogue_read_never_scans_the_answer_column(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("Who stole the silver?", "Kto ukradł srebro?")],
                                      choices=[("A bank.", "Bank.")])
        r.scan_choices = Mock()
        r.read = Mock(return_value=[])
        image = np.zeros((300, 600, 4), dtype=np.uint8)
        r.read_frame(Mock(), image, 0, 0, 0)
        r.scan_choices.assert_not_called()
        self.assertFalse(r.want_options(image, 10.0))
        image[250:270, 100:300:3, :3] = 240
        self.assertTrue(r.want_options(image, 10.0))
        self.assertFalse(r.want_options(image, 10.1))
        self.assertTrue(r.want_options(image, 10.6))

    def test_one_noisy_frame_does_not_hide_until_short_grace(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        image[42:60, 45:138:6, :3] = 238
        line = [(("Kwestia.", "speech", 1), (0,0,180,90,45,42,138,60), 20)]
        r.read = Mock(side_effect=[line, [], []])
        r.jobs.put((0, image, (0, 0)))
        r.jobs.put((0, np.zeros_like(image), (0, 0)))
        r.jobs.put((0, np.zeros_like(image), (0, 0)))
        r.on_text.side_effect = lambda text: None if text else r.stop()
        with patch("app.subtitles.time.monotonic", side_effect=[0, .1, .4]):
            r.ocr_loop()
        self.assertEqual([c.args[0] for c in r.on_text.call_args_list], [line, []])
        self.assertIsNone(r.points)

    def test_unreadable_frames_keep_visible_dialogue(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        image[42:60, 45:138:6, :3] = 238
        first = [(("Pierwsza", "first", 1), (0,0,180,90,45,42,138,60), 20)]
        second = [(("Druga", "second", 1), (0,0,180,90,45,42,138,60), 20)]
        r.read = Mock(side_effect=[first, [], [], second])
        for _ in range(4):
            r.jobs.put((0, image, (0, 0)))
        r.on_text.side_effect = lambda text: r.stop() if text == second else None
        with patch("app.subtitles.time.monotonic", side_effect=[0, 1, 5, 6]), \
                patch("app.subtitles.time.perf_counter", side_effect=[0,0,1,5,6,6]):
            r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([call.args[0] for call in r.on_text.call_args_list], [first, second])

    def test_dialogue_area_skips_side_controls(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("Enter", "Wejdź"), ("Exit", "Wyjdź"), ("Seriously?", "Serio?")])
        frame = np.zeros((607, 1148, 4), dtype=np.uint8)
        x, y, right, bottom = r.dialogue_bounds(1148, 607)
        image = frame[y:bottom, x:right]
        self.assertGreater(y, 310)
        self.assertGreater(x, 100)
        def line(left, top, text):
            return ([[left-x, top-y], [left+60-x, top-y], [left+60-x, top+20-y], [left-x, top+20-y]], text)
        engine = Mock(return_value=([line(145, 540, "Enter"), line(930, 430, "Exit"),
                                     line(235, 444, "Seriously?")], None))
        result = r.read(engine, image, x, y, (x, x+image.shape[1]))
        self.assertEqual([item[0][0] for item in result], ["Serio?"])
        engine.return_value = ([line(510, 480, "Enter")], None)
        self.assertEqual(r.read(engine, image, x, y, (x, x+image.shape[1])), [])
        engine.return_value = ([line(510, 480, "Enter!")], None)
        next_line = r.read(engine, image, x, y, (x, x+image.shape[1]))
        self.assertEqual(next_line[0][0][0], "Wejdź")
        self.assertEqual(next_line[0][1][:4], result[0][1][:4])
        self.assertEqual(next_line[0][1][4:], (510, 480, 570, 500))

    def test_menu_and_list_are_not_speech(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("reply", "Odpowiedz."), ("try again later", "Spróbuj później."),
                                       ("ashley", "Ashley!"), ("edgar williams is here", "Edgar jest tutaj."),
                                       ("seriously", "Serio?")])
        image = np.zeros((180, 800, 4), dtype=np.uint8)

        def read(*labels):
            rows = [([[300, y], [500, y], [500, y+18], [300, y+18]], label)
                    for y, label in zip(range(30, 180, 30), labels)]
            return r.read(Mock(return_value=(rows, None)), image, 0, 0, (0, 800))

        for label in ("Reply", "[Reply]", "Try Again", "Retry", "Try again...", "Ashley", "Edgar Williams"):
            with self.subTest(label=label):
                self.assertEqual(read(label), [])
        self.assertEqual(read("Ashley", "Edgar Williams"), [])
        self.assertEqual(read("Cancel", "Seriously?", "Confirm"), [])
        self.assertTrue(r.menu_visible)
        self.assertEqual(read("Ashley!")[0][0][0], "Ashley!")
        self.assertFalse(r.menu_visible)

    def test_modal_clears_previous_bubble_on_first_frame(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("reply", "Odpowiedz.")])
        r.showing = True
        rows = [([[100, 40], [200, 40], [200, 60], [100, 60]], t)
                for t in ("Cancel", "Reply", "Confirm")]
        r.load_engine = Mock(return_value=Mock(return_value=(rows, None)))
        r.jobs.put((0, np.zeros((180, 800, 4), dtype=np.uint8), (0, 0)))
        r.on_text.side_effect = lambda _: r.stop()
        r.jobs.get = Mock(side_effect=[r.jobs.get_nowait()])
        r.ocr_loop()
        r.on_error.assert_not_called()
        r.on_text.assert_called_once_with(subtitles.HIDE_NOW)

    def test_hp_key_icons_cannot_predict_williams(self):
        r = self.reader
        spoken = "E. W... Edgar Williams."
        r.matcher = subtitles.Matcher([("e w edgar williams", spoken), ("seriously", "Serio?")])
        image = np.zeros((180, 800, 4), dtype=np.uint8)

        def row(text, x, y):
            return ([[x, y], [x+50, y], [x+50, y+20], [x, y+20]], text)

        def read(*rows):
            return r.read(Mock(return_value=(rows, None)), image, 0, 0, (0, 800))

        for icon in ("(E)", "E.", "E!", "[E]", "E-W", "E.W...", "E W Ed..."):
            with self.subTest(icon=icon):
                self.assertEqual(read(row(icon, 660, 130)), [])
                self.assertEqual(r.matcher.cursor, -1)
        self.assertIsNone(r.matcher.find("E.", early=True))
        self.assertEqual(read(row("Seriously?", 370, 60), row("(E)", 660, 130))[0][0][0], "Serio?")
        self.assertEqual(read(row(spoken, 370, 60))[0][0][0], spoken)

    def test_cinematic_word_without_period_and_second_scan(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("checkmate", "Szach-mat."), ("Ashley", "Ashley!")])
        image = np.zeros((300, 800, 4), dtype=np.uint8)
        def row(y, text):
            return ([[340, y], [460, y], [460, y+20], [340, y+20]], text)
        engine = Mock(return_value=([row(245, "Checkmate")], None))
        result = r.read(engine, image, 10, 500, (10, 810))
        self.assertEqual(result[0][0][0], "Szach-mat.")
        engine.assert_called_once()
        engine = Mock(side_effect=[([], None), ([row(104, "Checkmate")], None)])
        result = r.read(engine, image, 10, 500, (10, 810))
        self.assertEqual(result[0][0][0], "Szach-mat.")
        self.assertEqual(result[0][1][4:], (380, 750, 440, 760))
        engine = Mock(side_effect=[([(row(120, "Ashley"))], None), ([], None)])
        self.assertEqual(r.read(engine, image, 10, 500, (10, 810)), [])

    def test_cinematic_caption_near_bottom_triggers_ocr(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("ashley what why", "Ashley, co… Dlaczego…?")])
        x, y, right, bottom = r.dialogue_bounds(897, 674)
        self.assertGreater(bottom, 660)
        image = np.zeros((bottom-y, right-x, 4), dtype=np.uint8)
        before = r.thumb(image)
        image[637-y:660-y, 412-x:666-x, :3] = 255
        self.assertTrue(r.changed(before, r.thumb(image)))
        points = [[a-x, b-y] for a, b in [(412, 637), (666, 637), (666, 660), (412, 660)]]
        engine = Mock(return_value=([(points, "Ashley, what... Why...?")], None))
        result = r.read(engine, image, x, y, (x, right))
        self.assertEqual(result[0][0][0], "Ashley, co… Dlaczego…?")

    def test_only_speech_below_choices_is_displayed(self):
        r = self.reader
        speech = "Thank you for all you've done. For all us workers, us pitiable ants."
        r.matcher = subtitles.Matcher([("Invite.", "Zaproś."), ("Express doubt.", "Wyrazić wątpliwości."),
                                       (speech, "Dziękujemy za wszystko.")])
        image = np.zeros((480, 1920, 4), dtype=np.uint8)
        choices = [([[680, y], [830, y], [830, y+20], [680, y+20]], label)
                   for y, label in [(30, "Invite."), (90, "Express doubt.")]]
        line = ([[100, 145], [850, 145], [850, 168], [100, 168]], speech)
        engine = Mock(return_value=(choices + [line], None))
        result = r.read(engine, image, 120, 600, (120, 2040))
        self.assertEqual([row[0][0] for row in result], ["Dziękujemy za wszystko."])
        self.assertGreater(result[0][1][1], 600 + 2 * 110)
        self.assertEqual(result[0][1][4:], (320, 890, 1820, 936))
        engine.return_value = (choices, None)
        self.assertEqual(r.read(engine, image, 120, 600, (120, 2040)), [])
        self.assertTrue(r.menu_visible)

    def test_front_carriage_voice_and_wrapped_speech(self):
        r = self.reader
        first = "Those boxes give me the creeps. If you're so eager, you go do it. I'm"
        r.matcher = subtitles.Matcher([(first + " staying put.", "Te pudła…"),
                                       ("Staying put is the safer option.", "Pozostanie…")])
        def row(text, x, y, end):
            return ([[x,y],[end,y],[end,y+18],[x,y+18]], text)
        frame = np.zeros((220, 900, 4), dtype=np.uint8)
        frame[100:118, 45:230, :3] = (85, 180, 210)
        frame[100:118, 240:850, :3] = 235
        for start in ([row("Front Carriage Voice:", 45, 100, 230), row(first, 240, 100, 850)],
                      [row("Front Carriage Voice: "+first, 45, 100, 850)]):
            engine = Mock(return_value=(start+[row("staying put.", 360, 127, 535)], None))
            result = r.read(engine, frame, 80, 420, (80, 980))
            self.assertEqual(result[0][0][0], "Te pudła…")
            box = result[0][1]
            self.assertGreaterEqual(box[0], 310)
            self.assertLessEqual(box[0], 320)
            self.assertEqual(box[4:], (box[0], 520, 930, 565))

    def test_detective_label_overshoots_both_white_lines(self):
        r = self.reader
        first = "The factory established an infirmary, with Dr Romme taking care of"
        r.matcher = subtitles.Matcher([(first + " the workers.", "W fabryce utworzono przychodnię.")])
        frame = np.zeros((220, 1500, 4), dtype=np.uint8)
        frame[90:108, 23:294:3, :3] = (85, 180, 210)
        frame[90:108, 305:1200:2, :3] = 235
        frame[122:140, 305:460:2, :3] = 235
        for scale in (1, 2):
            def row(text, x, y, end):
                return text, (80+x/scale, 420+y/scale, 80+end/scale, 420+(y+22)/scale)
            speech = row(first, 333, 88, 1200)
            for rows in ([row("Nahida4479 | Detective:", 23, 88, 330), speech],
                         [speech], [row("Nahida4479 | Detective: "+first, 23, 88, 1200)]):
                result = r.match_rows(rows+[row("the workers.", 305, 120, 460)],
                                      frame[::scale, ::scale].shape, frame, 80, 420, (80,1580))
                box = result[0][1]
                self.assertEqual(box[0], box[4], rows)
                self.assertTrue(294 <= box[0]-80 < 305, box)
                self.assertGreaterEqual(box[7], 420+140)

    def test_scaled_dialogue_reserves_speaker_and_covers_both_lines(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("Seriously? I cannot believe it.", "Serio? Nie wierzę.")])
        image = np.zeros((400, 1920, 4), dtype=np.uint8)
        engine = Mock(return_value=([
            ([[100, 60], [800, 60], [800, 80], [100, 80]], "Narrator|Hi: Seriously?"),
            ([[250, 90], [650, 90], [650, 110], [250, 110]], "I cannot believe it.")
        ], None))
        result = r.read(engine, image, 120, 600, (120, 2040))
        box = result[0][1]
        self.assertGreater(box[0], 320)
        self.assertEqual(box[4:], (box[0], 720, 1720, 820))

    def test_progress_counter_cannot_predict_dialogue(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("10 o clock are you sure", "10 wieczorem…"),
                                      ("Go home now", "Wracaj do domu"), ("Stars", "Gwiazdy")])
        self.assertIsNone(r.matcher.find("10", early=True))
        def row(label):
            return ([[260, 50], [330, 50], [330, 72], [260, 72]], label)
        image = np.zeros((200, 800, 4), dtype=np.uint8)
        engine = Mock(return_value=([row(t) for t in ("10", "15/30", "680000", "21d 6h", "Stars", "Go")], None))
        self.assertEqual(r.read(engine, image, 0, 0, (0, 800)), [])
        engine.return_value = ([row("10 o'clock")], None)
        self.assertEqual(r.read(engine, image, 0, 0, (0, 800))[0][0][0], "10 wieczorem…")

    def test_settings_icons_and_hud_are_not_dialogue(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("D", "D"), ("E W Edgar Williams", "E. W... Edgar Williams."),
                                      ("Jump!", "Skacz!"), ("Enter.", "Wejdź."), ("Settings", "Ustawienia")])
        def word(text, left):
            return ([[left, 70], [left+40, 70], [left+40, 90], [left, 90]], text)
        image = np.zeros((180, 800, 4), dtype=np.uint8)
        engine = Mock(return_value=([word(t, 360) for t in ("D", "E", "W", "Settings", "Alt")]
                                    + [word("Jump", 670), word("Enter", 100)], None))
        self.assertEqual(r.read(engine, image, 0, 0, (0, 800)), [])
        engine.return_value = ([word("Jump!", 360)], None)
        self.assertEqual(r.read(engine, image, 0, 0, (0, 800))[0][0][0], "Skacz!")

    def test_full_translation_ignores_full_ocr_and_small_jitter(self):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.draw = Mock()
        text = ("To jest cały dialog.", "complete", 1.0)
        bubbles.show([(text, (230, 444, 860, 510), 22)])
        bubbles.show([(text, (232, 445, 861, 509), 22)])
        bubbles.draw.assert_called_once()
        self.assertEqual(bubbles.draw.call_args.args[2], text[0])
        win.withdraw.assert_not_called()
        bubbles.root.after.assert_not_called()

    def test_factory_never_appended_when_button_recognition_flickers(self):
        r = self.reader
        speech = "Master Detective, what does this safe represent?"
        question = "Mistrzu detektywie, co symbolizuje ten sejf?"
        r.matcher = subtitles.Matcher([(speech, question), ("A factory.", "Fabryka.")],
                                      choices=[("A bank.", "Bank."), ("A factory.", "Fabryka.")])
        frame = np.zeros((200,900,4), dtype=np.uint8)
        line = ([[180,135],[780,135],[780,160],[180,160]],"Ashley | Assistant: "+speech)
        option = ([[525,40],[630,40],[630,60],[525,60]],"A factory.")
        for rows in ([line], [option,line], [line], [option,line]):
            result = r.read(Mock(return_value=(rows,None)),frame,0,0,(0,900))
            self.assertEqual(result[0][0][0],question)
        hits = [(("Fabryka.", "afactory", 1), (525,40,630,60),20),
                ((question, "masterdetective", 1), (350,135,780,160),25)]
        self.assertEqual(r.panel(hits,frame,0,0)[0][0][0],question)

    def test_five_choices_are_separate_from_identical_spoken_line(self):
        r = self.reader
        options = [("The key was copied.", "Skopiowano klucz."),
                   ("The rich man lied.", "Bogacz skłamał."),
                   ("The silver leaked out.", "Srebro wyciekło."),
                   ("The safe door had a secret compartment.", "Skrytka."),
                   ("A magic box.", "Magiczne pudełko.")]
        r.matcher = subtitles.Matcher([("A magic box?", "Magiczne pudełko?"),
                                       ("Who stole the silver?", "Kto ukradł srebro?")], choices=options)
        def row(text, x, y, width):
            return ([[x,y],[x+width,y],[x+width,y+20],[x,y+20]], text)
        img = np.zeros((606,1519,4), dtype=np.uint8)
        labels = [row(t,160,y,230) for t,y in (
            ("The key was copied.",90), ("The rich man lied.",190),
            ("The silver leaked out.",290), ("The safe door had a secret",390),
            ("compartment.",415), ("A magic box.",510))]
        engine = Mock(side_effect=[(labels, None), ([row("Who stole the silver?",340,65,278)], None)])
        r.choices = r.scan_choices(engine,img,97,115,0.0)
        result = r.read_frame(engine,img,97,115,0)
        self.assertEqual(len(r.choices), 5)
        self.assertEqual(r.choices[-1][0], "Magiczne pudełko.")
        self.assertEqual(result[0][0][0], "Kto ukradł srebro?")
        self.assertGreater(result[0][1][1], r.choices[-1][2])
        # A stale/failed side scan must not leak the duplicate into the panel.
        r.choices = ()
        side = row("A magic box.", 610, 30, 130)
        dialogue = row("Who stole the silver?", 290, 135, 250)
        engine = Mock(return_value=([side,dialogue],None))
        out = r.read(engine, img[:220,:900], 0,0,(0,900))
        self.assertEqual(out[0][0][0], "Kto ukradł srebro?")
        engine.return_value = ([row("A magic box?", 380, 135, 130)],None)
        self.assertEqual(r.read(engine,img[:220,:900],0,0,(0,900))[0][0][0],"Magiczne pudełko?")

    def test_ashley_does_not_replace_deduction_or_move_bubble(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("Ashley.", "Ashley."),
                                       ("An immaculate deduction.", "Nieskazitelna dedukcja.")])
        frame = np.zeros((210,800,4),dtype=np.uint8)
        frame[90:112,100:296:3,:3] = (85,190,228)
        frame[90:112,317:605:3,:3] = 235
        def row(left,right,label):
            return ([[left,88],[right,88],[right,115],[left,115]],label)
        name = row(98,185,"Ashley.")
        role = row(192,300,"Assistant:")
        speech = row(315,606,"An immaculate deduction.")
        merged = row(98,606,"Ashley | Assistant: An immaculate deduction.")
        with patch("sys.platform","win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win,canvas))
        canvas.bbox.return_value = (7,5,220,28)
        for rows in ([merged], [name], [name,role,speech], [speech], [name], [merged]):
            result = r.match_rows(r.lines(rows,keep_speaker=True),frame.shape,frame,0,0,(0,800))
            if rows == [name]:
                self.assertEqual(result, [])
                continue
            self.assertEqual(result[0][0][0],"Nieskazitelna dedukcja.")
            bubbles.show(result)
        win.geometry.assert_called_once()
        self.assertGreaterEqual(bubbles.last_bounds[0],296)

    def test_speaker_role_and_missing_label_keep_original_name(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("Who stole the silver?", "Kto ukradł srebro?")])
        img = np.zeros((200,900,4),dtype=np.uint8)
        img[93:108,93:280:3,:3] = (85,190,228)
        speech = ([[300,90],[540,90],[540,110],[300,110]], "Who stole the silver?")
        for name in ("Ashley | Assistant:", "Azure Assistant", None):
            rows = [speech]
            if name:
                rows.insert(0, ([[90,90],[280,90],[280,110],[90,110]],name))
            out = r.read(Mock(return_value=(rows,None)),img,0,0,(0,900))
            self.assertEqual(out[0][0][0], "Kto ukradł srebro?")
            self.assertGreaterEqual(out[0][1][0],280)
            self.assertEqual(out[0][1][0],out[0][1][4])

    def test_choice_hover_keeps_three_rows_until_exit(self):
        r = self.reader
        options = [("I could say the same to you.", "Tak samo."),
                   ("What are you doing here?", "Co tu robisz?"),
                   ("Alive and kicking, as expected...", "W formie.")]
        r.matcher = subtitles.Matcher([], choices=options)
        image = np.zeros((720, 1400, 4), dtype=np.uint8)
        rows = [([[240,y],[470,y],[470,y+20],[240,y+20]], text)
                for y,(text,_) in zip((130,205,280),options)]
        engine = Mock(return_value=(rows, None))
        visible = r.scan_choices(engine, image, 100, 200, 0)
        self.assertEqual(len(visible), 3)
        self.assertEqual(visible[1][0], "Co tu robisz?")
        for _, left, mid, width, size in visible:
            self.assertGreater(left, 100+int(1400*.43)+470)
            self.assertLessEqual(left+width, 1500)
        engine.return_value = ([rows[0], rows[2]], None)
        self.assertEqual(r.scan_choices(engine, image, 100, 200, 1.2), visible)
        engine.return_value = ([], None)
        self.assertEqual(r.scan_choices(engine, image, 100, 200, 1.5), visible)
        self.assertEqual(r.scan_choices(engine, image, 100, 200, 2.2), ())

    def test_shorter_confirmed_question_wins_with_similar_bright_pixels(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        image = np.zeros((90,180,4),dtype=np.uint8)
        image[42:60,45:138:6,:3] = 238
        box = (0,0,180,90,45,42,138,60)
        first = [(("Zakaz wynoszenia Silverium.", "howeverthecompanyhasastrictban", 1),box,20)]
        second = [(("Jak więc wydobyły Silverium?", "sohowdidtheygetitout", 1),box,20)]
        r.read = Mock(side_effect=[first,second])
        other = image.copy()
        other[42:60,48:141:6,:3] = 238
        r.jobs.put((0,image,(0,0)))
        r.jobs.put((0,other,(0,0)))
        r.on_text.side_effect = lambda text: r.stop() if text == second else None
        with patch("app.subtitles.time.perf_counter",side_effect=[0,0,.3,.3]):
            r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([c.args[0] for c in r.on_text.call_args_list],[first,second])

    def test_choices_do_not_pin_vanished_subtitle(self):
        r = self.reader
        r.jobs = queue.Queue()
        r.load_engine = Mock()
        r.choices = (("Surowe Silverium.",130,40,45,12),)
        image = np.zeros((90,180,4),dtype=np.uint8)
        image[42:60,45:138:6,:3] = 238
        line = [(("Kwestia", "speech", 1),(0,0,180,90,45,42,138,60),20)]
        r.read = Mock(side_effect=[line,[],[]])
        for frame in (image, np.full_like(image,255), np.full_like(image,255)):
            r.jobs.put((0,frame,(0,0)))
        r.on_text.side_effect = lambda text: r.stop() if not text else None
        with patch("app.subtitles.time.monotonic",side_effect=[0,.17,.42]):
            r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([c.args[0] for c in r.on_text.call_args_list],[line,[]])

    def test_fast_misses_keep_dialogue_until_grace_expires(self):
        r = self.reader
        r.load_engine = Mock()
        r.jobs = queue.Queue()
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        first, second = [(("Pierwsza", "first", 1), (), 20)], [(("Druga", "second", 1), (), 20)]
        results = iter([first, [], [], second, [], [], []])
        def read(*args):
            return next(results)
        r.read = read
        for _ in range(7):
            r.jobs.put((0, image, (0, 0)))
        r.on_text.side_effect = lambda text: None if text else r.stop()
        with patch("app.subtitles.time.monotonic", side_effect=[0, .1, .2, .3, .4, 2.6, 3.2]):
            r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([call.args[0] for call in r.on_text.call_args_list], [first, second, []])

    def test_fade_does_not_flash_or_delay_next_line(self):
        r = self.reader
        r.load_engine = Mock()
        r.jobs = queue.Queue()
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        line = [(("Pierwsza", "first", 1), (), 20)]
        next_line = [(("Druga", "second", 1), (), 20)]
        readings = [line, [], [], line, [], [], line, [], next_line]
        times = [0, 3, 3.1, 3.2, 4, 6.8, 6.9, 7, 7.1]
        for _ in readings:
            r.jobs.put((0, image, (0, 0)))
        r.read = Mock(side_effect=readings)
        r.on_text.side_effect = lambda text: r.stop() if text == next_line else None
        with patch("app.subtitles.time.monotonic", side_effect=times):
            r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([call.args[0] for call in r.on_text.call_args_list], [line, line, [], next_line])

    def replay(self, steps):
        """Drive the real dialogue loop through a scene, one screen at a time, as the capture loop does."""
        r = self.reader
        r.load_engine = Mock()
        shown, current, clock = [], [None], [0.0]
        steps = iter(steps)

        class Screens:
            def get(self, timeout=None):
                try:
                    name, frame, result, text = next(steps)
                except StopIteration:
                    r.stop()
                    raise queue.Empty
                current[0] = (name, result, text)
                clock[0] += .25
                for _ in range(2):
                    r.watch(frame)
                return 0, frame, (0, 0)

            def get_nowait(self):
                raise queue.Empty

        def read(*args):
            name, result, text = current[0]
            r.saw_text = text
            return result
        r.jobs = Screens()
        r.read = Mock(side_effect=read)
        def show(text):
            if not shown or shown[-1][1] != text:
                shown.append((current[0][0], text))
        r.on_text.side_effect = show
        r.stopped.wait = Mock()
        with patch("app.subtitles.time.monotonic", side_effect=lambda: clock[0]), \
                patch("app.subtitles.time.perf_counter", side_effect=lambda: clock[0]):
            r.ocr_loop()
        r.on_error.assert_not_called()
        return shown

    @staticmethod
    def lettering(*rows):
        frame = np.zeros((90, 180, 4), dtype=np.uint8)
        for top, left, right, step in rows:
            frame[top:top+12, left:right:step, :3] = 238
        return frame

    def test_whole_scene_shows_each_line_once_and_never_keeps_an_old_one(self):
        two_rows = self.lettering((30, 45, 150, 6), (50, 45, 150, 6))
        short = self.lettering((70, 45, 90, 5))
        both = self.lettering((30, 45, 150, 6), (50, 45, 150, 6), (70, 45, 90, 5))
        empty = self.lettering()
        a = [(("Dwie linijki.", "a", 1), (0, 0, 180, 90, 45, 30, 150, 62), 20)]
        b = [(("Krótka.", "b", 1), (0, 0, 180, 90, 45, 70, 90, 82), 20)]
        steps = ([("A", two_rows, a, True)] * 3
                 + [("B", short, b, True)] * 3
                 + [("cisza", empty, [], False)] * 3
                 + [("opcje", empty, [], True)] * 2
                 + [("A znowu", two_rows, a, True)] * 2
                 + [("A pod B", both, b, True)] * 2)
        shown = self.replay(steps)
        self.assertEqual(shown, [("A", a), ("B", []), ("B", b), ("cisza", []), ("A znowu", a), ("A pod B", b)])

    def test_line_that_reads_as_other_text_is_not_kept_on_screen(self):
        page = self.lettering((30, 45, 150, 6), (50, 45, 150, 6))
        a = [(("Dwie linijki.", "a", 1), (0, 0, 180, 90, 45, 30, 150, 62), 20)]
        shown = self.replay([("A", page, a, True)] + [("inny tekst", page, [], True)] * 16)
        self.assertEqual(shown, [("A", a), ("inny tekst", [])])
        self.assertIsNone(self.reader.points)
        self.assertFalse(self.reader.showing)

    def test_unreadable_frames_alone_never_hide_a_line_that_is_still_there(self):
        page = self.lettering((30, 45, 150, 6), (50, 45, 150, 6))
        a = [(("Dwie linijki.", "a", 1), (0, 0, 180, 90, 45, 30, 150, 62), 20)]
        shown = self.replay([("A", page, a, True)] + [("nic", page, [], False)] * 16)
        self.assertEqual(shown, [("A", a)])

    @patch("sys.platform", "linux")
    def test_game_leaving_the_front_hides_the_line_at_once_and_stops_reading(self):
        r = self.reader
        frame = self.lettering((30, 45, 150, 6))
        polls = iter([self.rect, self.rect, False, False])
        asked = []
        def poll():
            try:
                asked.append(next(polls))
            except StopIteration:
                r.stop()
                asked.append(None)
            return asked[-1]
        grabs = []
        def grab(sct, rect):
            grabs.append(len(asked))
            r.showing = True
            return frame, (0, 0)
        r.game.poll = Mock(side_effect=poll)
        r.grab = Mock(side_effect=grab)
        r.stopped.wait = Mock()
        with patch("app.subtitles.threading.Thread"):
            r.run()
        r.on_error.assert_not_called()
        self.assertEqual([c.args[0] for c in r.on_text.call_args_list], [subtitles.HIDE_NOW])
        self.assertFalse(r.showing)
        self.assertTrue(grabs)
        self.assertLess(max(grabs), 3, "no screen is read while the game is not in front")

