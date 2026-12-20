import os
import queue
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from app import subtitles, window_capture
from app.main import friendly


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.blank = Mock()
        self.reader = subtitles.Reader(None, Mock(), Mock(), self.blank)
        self.reader.game.window = self.reader.active_window = 17
        self.rect = (30, 70, 180, 90)

    @patch("sys.platform", "linux")
    @patch.object(window_capture, "spectacle")
    @patch.object(window_capture, "Composite")
    def test_overlay_stays_visible_and_connection_is_reused(self, composite, fallback):
        image = np.full((90, 180, 4), 35, dtype=np.uint8)
        composite.return_value.grab.return_value = image
        self.reader.showing = True
        for _ in range(3):
            frame, origin = self.reader.grab(None, self.rect)
            self.assertIs(frame, image)
            self.assertEqual(origin, (55, 128))
            composite.return_value.grab.assert_called_with(129, 26, 25, 58)
        composite.assert_called_once_with(17)
        self.reader.close_capture()
        composite.return_value.close.assert_called_once()
        fallback.assert_not_called()
        self.blank.assert_not_called()

    @patch("sys.platform", "linux")
    @patch.object(window_capture, "spectacle")
    @patch.object(window_capture, "Composite")
    def test_black_frame_and_focus_change(self, composite, fallback):
        frame = np.zeros((90, 180, 4), dtype=np.uint8)
        frame[:, :, 3] = 255
        composite.return_value.grab.return_value = frame
        self.reader.game.poll = Mock(side_effect=[self.rect, False])
        fallback.return_value = frame
        self.assertEqual(self.reader.grab(None, self.rect)[0].shape, (26, 129, 4))
        self.assertIsNone(self.reader.grab(None, self.rect))
        self.assertEqual(fallback.call_count, 2)
        composite.assert_called_once()
        self.blank.assert_not_called()

    def test_spectacle_active_window_and_frozen_env(self):
        def capture(cmd, **kwargs):
            self.assertIn("-a", cmd)
            self.assertNotIn("-f", cmd)
            self.assertEqual(kwargs["env"]["LD_LIBRARY_PATH"], "/system")
            Image.new("RGB", (4, 2), "red").save(cmd[-1])

        with patch.object(sys, "frozen", True, create=True), patch.dict(os.environ, {
            "LD_LIBRARY_PATH": "/bundle", "LD_LIBRARY_PATH_ORIG": "/system"
        }), patch.object(subprocess, "run", side_effect=capture):
            frame = window_capture.spectacle(2, 1)
            self.assertEqual(frame.shape, (1, 2, 4))
            self.assertEqual(frame[0, 0, :3].tolist(), [0, 0, 255])
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")

    def test_capture_error_is_not_a_pak_error(self):
        message = friendly(subprocess.CalledProcessError(1, ["spectacle", "-a"]))
        self.assertIn("Spectacle", message)
        self.assertNotIn("pak", message.lower())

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
        next_line = r.read(engine, image, x, y, (x, x+image.shape[1]))
        self.assertEqual(next_line[0][0][0], "Wejdź")
        self.assertEqual(next_line[0][1][:4], result[0][1][:4])
        self.assertEqual(next_line[0][1][4:], (510, 480, 570, 500))

    def test_scaled_dialogue_covers_speaker_and_both_lines(self):
        r = self.reader
        r.matcher = subtitles.Matcher([("Seriously? I cannot believe it.", "Serio? Nie wierzę.")])
        image = np.zeros((400, 1920, 4), dtype=np.uint8)
        engine = Mock(return_value=([
            ([[100, 60], [800, 60], [800, 80], [100, 80]], "Narrator|Hi: Seriously?"),
            ([[250, 90], [650, 90], [650, 110], [250, 110]], "I cannot believe it.")
        ], None))
        result = r.read(engine, image, 120, 600, (120, 2040))
        self.assertEqual(result[0][1][4:], (320, 720, 1720, 820))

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

    def test_full_line_visible_immediately_and_small_jitter_ignored(self):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.draw = Mock()
        bubbles.left_down = Mock(return_value=False)
        text = ("To jest cały dialog.", "complete", 1.0)
        bubbles.show([(text, (230, 444, 860, 510), 22)])
        canvas.itemconfigure.assert_called_with("translation", text=text[0])
        bubbles.show([(text, (232, 445, 861, 509), 22)])
        bubbles.draw.assert_called_once()
        win.withdraw.assert_not_called()
        bubbles.root.after.assert_not_called()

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
        with patch("app.subtitles.time.monotonic", side_effect=[0, .1, .2, .3, .4, .6, 1.2]):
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
        times = [0, 3, 3.2, 3.5, 4, 4.8, 4.9, 5, 5.1]
        for _ in readings:
            r.jobs.put((0, image, (0, 0)))
        r.read = Mock(side_effect=readings)
        r.on_text.side_effect = lambda text: r.stop() if text == next_line else None
        with patch("app.subtitles.time.monotonic", side_effect=times):
            r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([call.args[0] for call in r.on_text.call_args_list], [line, line, [], next_line])
