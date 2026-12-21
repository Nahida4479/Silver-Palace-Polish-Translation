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
        win.geometry.assert_called_with("124x49+538+498")
        bubbles.draw(win, canvas, "Serio?", box, 20)
        win.geometry.assert_called_once()
        paint.assert_called_once()
        canvas.bbox.return_value = (7, 8, 712, 83)
        bubbles.draw(win, canvas, "Dłuższa kwestia " * 9, box, 20)
        win.geometry.assert_called_with("720x88+240+478")

    @patch("app.bubble_style.paint")
    def test_typewriter_uses_one_geometry_until_dialogue_changes(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.left_down = Mock(return_value=False)
        canvas.bbox.return_value = (20, 14, 235, 44)
        viewport = (240, 450, 960, 600)
        text = "Poczekaj chwilę, proszę."
        for fraction, right, bottom in ((.1, 440, 526), (.4, 560, 526),
                                        (.8, 756, 526), (1, 800, 552)):
            box = (*viewport, 400, 500, right, bottom)
            bubbles.show([((text, "waitamomentplease", fraction), box, 20)])
        self.assertEqual([c.args[0] for c in win.geometry.call_args_list],
                         ["404x49+398+488", "406x68+398+488"])
        self.assertEqual(canvas.coords.call_args.args[1:], (9, 14))
        canvas.itemconfigure.assert_called_with("translation", text="Poczekaj")
        with patch("app.subtitles.time.monotonic", return_value=bubbles.reveals["waitamomentplease"][0]+2):
            bubbles.animate()
        canvas.itemconfigure.assert_called_with("translation", text=text)
        bubbles.show([(("Tak!", "yes", 1), (*viewport, 570, 490, 630, 510), 20)])
        self.assertEqual(win.geometry.call_count, 3)
        bubbles.hide()
        bubbles.show([((text, "waitamomentplease", 1), (*viewport, 400, 480, 800, 530), 20)])
        self.assertEqual(win.geometry.call_count, 4)

    def test_speaker_ocr_drift_does_not_move_or_restart_bubble(self):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.left_down = Mock(return_value=False)
        bubbles.draw = Mock()
        for edge, top, end, fraction in [(480, 519, 570, .13), (493, 520, 800, .55),
                                          (96, 512, 980, .78), (487, 516, 1220, 1)]:
            box = (edge, top, 1519, 721, edge, 610, end, 661)
            bubbles.show([(("Kto ukradł srebro?", "whostolethesilver", fraction), box, 20)])
        bubbles.draw.assert_called_once()
        self.assertEqual(bubbles.shown[0][1][0],480)

    @patch("app.subtitles.time.monotonic")
    def test_quick_dialogue_carries_once_not_a_choice_or_history(self, clock):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.left_down = Mock(return_value=False)
        bubbles.draw = Mock()

        def show(t, text, source):
            clock.return_value = t
            bubbles.show([((text, source, 1), (10, 30, 600, 240, 150, 100, 440, 130), 20)])

        show(0, "Zgadza się.", "thatsright")
        show(.2, "Zgadza się.", "thatsright")
        show(.4, "Musimy iść.", "wemustgo")
        canvas.itemconfigure.assert_called_with("translation", text="Zgadza się.\nMusimy")
        clock.return_value = .6
        bubbles.animate()
        canvas.itemconfigure.assert_called_with("translation", text="Zgadza się.\nMusimy iść.")
        show(.8, "Szybko!", "hurry")
        canvas.itemconfigure.assert_called_with("translation", text="Musimy iść.\nSzybko!")
        show(5, "Fabryka.", "afactory")
        canvas.itemconfigure.assert_called_with("translation", text="Fabryka.")
        bubbles.choices = (("Fabryka.", 550, 150, 140, 16),)
        show(5.5, "Kto ukradł srebro?", "whostolethesilver")
        canvas.itemconfigure.assert_called_with("translation", text="Kto")
        bubbles.hide()
        show(5.8, "Nie.", "no")
        canvas.itemconfigure.assert_called_with("translation", text="Nie.")

    @patch("app.bubble_style.paint")
    def test_growing_ocr_matches_do_not_move_window(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.left_down = Mock(return_value=False)
        for i, src in enumerate(("master", "masterdetective", "masterdetectivewhat", "masterdetectivewhatdoes")):
            canvas.bbox.return_value = (20, 14, 150 + 85*i, 45)
            left = 400 + i*30
            box = (left, 490, 1300, 710, left, 550, left+140+i*65, 575)
            bubbles.show([(("Tak " + src, src, 1), box, 20)])
        self.assertEqual(win.geometry.call_count,4)
        self.assertEqual({call.args[0].split("+",1)[1] for call in win.geometry.call_args_list}, {"400+537"})
        self.assertEqual(bubbles.previous_line, "")

    @patch("app.bubble_style.paint")
    def test_new_partial_dialogue_uses_its_own_speaker_boundary(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.left_down = Mock(return_value=False)
        canvas.bbox.return_value = (10, 5, 490, 38)
        for left, text, src in ((333, "Poprzednia kwestia", "previousline"),
                                (301, "W fabryce utworzono przychodnię.", "thefactory")):
            box = (left, 490, 1400, 710, left, 550, 950, 575)
            bubbles.show([((text, src, .5), box, 20)])
            self.assertEqual(bubbles.last_bounds[0], left)

    @patch("app.subtitles.time.monotonic")
    def test_brief_line_stays_readable_until_click(self, clock):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.left_down = Mock(return_value=False)
        bubbles.draw = Mock()
        box = (10, 30, 600, 240, 150, 100, 440, 130)
        text = "Ma nadzieję, że pociąg mu pomoże."
        clock.return_value = 0
        bubbles.show([((text, "hehopes", 1), box, 20)])
        clock.return_value = .5
        bubbles.show([], True)
        self.assertTrue(bubbles.shown)
        canvas.itemconfigure.assert_called_with("translation", text=text)
        bubbles.root.after.assert_called_with(round((bubbles.reading_deadline()-.5)*1000), bubbles.expire)
        cancelled = bubbles.root.after_cancel.call_count
        bubbles.show([], True)
        self.assertEqual(bubbles.root.after_cancel.call_count, cancelled)
        bubbles.left_down.return_value = True
        self.assertTrue(bubbles.poll_click())
        self.assertEqual(bubbles.shown, [])
        bubbles.root.after_cancel.assert_called()
        self.assertFalse(bubbles.poll_click())
        bubbles.show([((text, "hehopes", 1), box, 20)])
        self.assertEqual(bubbles.shown, [])
        clock.return_value = 1
        bubbles.show([((text, "hehopes", 1), box, 20)])
        canvas.itemconfigure.assert_called_with("translation", text=text)
        clock.return_value = 20
        bubbles.show([], True)
        self.assertEqual(bubbles.shown, [])

    @patch("app.bubble_style.paint")
    def test_partial_speech_reserves_only_its_length_and_wraps(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.left_down = Mock(return_value=False)
        canvas.bbox.return_value = (9, 5, 300, 30)
        box = (420, 600, 1650, 760, 420, 640, 520, 665)
        bubbles.show([(("(Ma nadzieję, że pociąg pomoże…)", "hehopes", .25), box, 20)])
        self.assertEqual(win.geometry.call_args.args[0], "404x35+420+635")
        self.assertEqual(canvas.create_text.call_args.kwargs["width"], 480-18)
        bubbles.show([(("(Ma nadzieję, że pociąg pomoże…)", "hehopes", 1), (*box[:6], 900, 665), 20)])
        self.assertEqual(win.geometry.call_args.args[0], "484x35+420+635")

    def test_gold_name_followed_by_white_speech_is_not_only_a_label(self):
        import numpy as np
        image = np.zeros((40, 400, 3), np.uint8)
        image[10:30, 20:150:3] = (40, 180, 220)
        self.assertTrue(subtitles.Reader.gold_label(image, (10, 5, 160, 35), 0, 0, 400, 40))
        image[12:28, 162:190:2] = (240, 240, 240)
        self.assertFalse(subtitles.Reader.gold_label(image, (10, 5, 195, 35), 0, 0, 400, 40))

    def test_no_long_paragraph_above_new_question(self):
        with patch("sys.platform","win32"):
            bubbles = subtitles.Bubbles(Mock(),"Sans")
        bubbles.make = Mock(return_value=(Mock(),Mock()))
        bubbles.draw = Mock()
        bubbles.left_down = Mock(return_value=False)
        box = (0,0,1000,220,100,80,900,165)
        with patch("app.subtitles.time.monotonic",return_value=0):
            bubbles.show([(("Jednak w firmie obowiązuje surowy zakaz wynoszenia Silverium z fabryki.",
                            "howeverthecompany",1),box,22)])
        with patch("app.subtitles.time.monotonic",return_value=1):
            bubbles.show([(("Jak więc wydobyły Silverium?", "sohow",1),box,22)])
        self.assertEqual(bubbles.previous_line,"")
        self.assertEqual(bubbles.draw.call_args.args[2],"Jak więc wydobyły Silverium?")

    def test_word_schedule_accelerates_and_caps_duration(self):
        schedule = subtitles.Bubbles.word_schedule
        self.assertLess(schedule("Bardzo długa odpowiedź.", "yes")[1],
                        schedule("Bardzo długa odpowiedź.", "a very long answer indeed")[1])
        ends, delay = schedule("słowo " * 60, "word" * 60)
        self.assertLessEqual((len(ends)-1)*delay, 1.651)

    @patch("app.bubble_style.paint")
    def test_two_silverium_options_are_independent_of_question(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        windows = [(Mock(),Mock()) for _ in range(3)]
        for win, canvas in windows:
            canvas.bbox.return_value = (4,2,172,23)
        bubbles.make = Mock(side_effect=windows)
        bubbles.left_down = Mock(return_value=False)
        bubbles.choice_sources = frozenset({"rawsilverium", "highpuritysilverium"})
        choices = (("Surowe Silverium.", 1466,722,432,19),
                   ("Silverium o wysokiej czystości.",1532,799,366,19))
        text = "W zagadce skradziono srebro bogacza."
        question = [((text,"intheriddle",1),(115,836,1805,1080,409,915,1203,985),23)]
        late = [((choices[1][0],"highpuritysilverium",1),
                 (115,702,1805,1080,1320,790,1500,811),20)]
        bubbles.show_choices(choices)
        for result in (late, question, late, question):
            bubbles.show(result)
        self.assertEqual(len(bubbles.choice_pool),2)
        self.assertEqual(len(bubbles.pool),1)
        for (win, canvas), (label,x,mid,_,_) in zip(bubbles.choice_pool, choices):
            self.assertEqual(canvas.create_text.call_args.kwargs["text"],label)
            win.geometry.assert_called_once_with(f"177x25+{x}+{mid-12}")
        self.assertEqual(bubbles.previous_line,"")
        self.assertEqual(bubbles.pool[0][1].create_text.call_args.kwargs["text"],text)
        self.assertEqual(bubbles.pool[0][1].create_text.call_args.kwargs["font"],("Sans",-23))
        windows[2][0].geometry.assert_called_once_with("798x74+407+913")

    def test_single_line_choices_do_not_replace_dialogue(self):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        canvas.bbox.side_effect = [(0, 0, 110, 22), (0, 0, 92, 20), (0, 0, 92, 20)]
        choices = (("Co tu robisz?", 900, 500, 100, 18),)
        bubbles.show_choices(choices)
        bubbles.show_choices(choices)
        win.geometry.assert_called_once_with("97x22+900+489")
        canvas.itemconfigure.assert_called_once()
        self.assertEqual(bubbles.pool, [])
        bubbles.show_choices(())
        win.withdraw.assert_called_once()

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
