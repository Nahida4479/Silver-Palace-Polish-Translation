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
            self.assertEqual(origin, (30, 70))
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
        self.assertIs(self.reader.grab(None, self.rect)[0], fallback.return_value)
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

    def test_single_miss_keeps_text_but_two_clear_it(self):
        r = self.reader
        r.load_engine = Mock()
        r.jobs = queue.Queue()
        image = np.zeros((90, 180, 4), dtype=np.uint8)
        first, second = ["pierwsza"], ["druga"]
        results = iter([first, [], second, [], []])
        def read(*args):
            return next(results)
        r.read = read
        for _ in range(5):
            r.jobs.put((0, image, (0, 0), (0, 0, 180, 90), True, False))
        r.on_text.side_effect = lambda text: None if text else r.stop()
        r.ocr_loop()
        r.on_error.assert_not_called()
        self.assertEqual([call.args[0] for call in r.on_text.call_args_list], [first, second, []])
