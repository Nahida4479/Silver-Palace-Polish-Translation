import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from app import bubble_style, subtitles, theme


class DisplayTest(unittest.TestCase):
    def test_palette_and_frame(self):
        for invalid in ([], ["red"], ["#000000"] * 5, None):
            self.assertEqual(bubble_style.palette(invalid), bubble_style.DEFAULT)
        colors = ("#111111", "#332244", "#112244", "#663322")
        for n in range(1, 5):
            selected = bubble_style.palette(list(colors[:n]))
            self.assertEqual(selected, colors[:n])
            panel = bubble_style.frame(440, 96, selected)
            self.assertEqual(panel.getpixel((40, 48)) == panel.getpixel((400, 48)), n == 1)
        self.assertNotEqual(bubble_style.foreground(["#ffffff"]), bubble_style.foreground(["#000000"]))

    @patch("app.bubble_style.paint")
    def test_bubble_measures_whole_line_and_keeps_anchor(self, paint):
        canvas, win = Mock(), Mock()
        bubbles = subtitles.Bubbles.__new__(subtitles.Bubbles)
        bubbles.family, bubbles.hidden = "Sans", False
        bubbles.colors = bubble_style.DEFAULT
        box = (240, 450, 960, 600, 540, 500, 660, 545)
        canvas.bbox.return_value = (7, 8, 67, 33)
        bubbles.draw(win, canvas, "Serio?", box, 20)
        win.geometry.assert_called_with("160x73+520+486")
        bubbles.draw(win, canvas, "Serio?", box, 20)
        win.geometry.assert_called_once()
        paint.assert_called_once()
        canvas.bbox.return_value = (7, 8, 712, 83)
        bubbles.draw(win, canvas, "Dłuższa kwestia " * 9, box, 20)
        win.geometry.assert_called_with("720x97+240+474")

    def test_duplicate_portrait_does_not_hide_local_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            bundled = directory / "assets"
            bundled.mkdir()
            for name in ("munin", "hugin"):
                Image.new("RGB", (200, 200), "blue").save(bundled / (name + ".png"))
            with patch.object(theme.sys, "frozen", True, create=True), \
                    patch.object(theme.sys, "_MEIPASS", tmp, create=True), \
                    patch.object(theme.sys, "executable", str(directory / "Spolszczenie")):
                self.assertNotEqual(theme.portrait("Munin").tobytes(), theme.portrait("Hugin").tobytes())
                Image.new("RGB", (200, 200), "green").save(directory / "munin.webp")
                portrait = theme.portrait("Munin")
                self.assertGreater(portrait.getpixel((26, 26))[1], 120)
                self.assertLess(portrait.getpixel((26, 26))[2], 10)
                self.assertEqual(portrait.getpixel((0, 0))[3], 0)
