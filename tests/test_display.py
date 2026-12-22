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
        win.geometry.assert_called_with("422x88+538+478")

    def test_every_bubble_has_the_plain_thin_border(self):
        colors = bubble_style.DEFAULT
        for w, h in ((60, 30), (580, 38), (700, 70), (900, 140)):
            panel = bubble_style.frame(w, h, colors)
            inside = panel.getpixel((w // 2, h // 2))
            self.assertNotEqual(panel.getpixel((1, h // 2)), inside)
            for x, y in ((w // 2, 5), (w // 2, 7), (10, 10), (w - 11, h - 11)):
                same_column = panel.getpixel((x, h // 2))
                self.assertLessEqual(max(abs(a - b) for a, b in zip(panel.getpixel((x, y)), same_column)), 1,
                                     f"no ornament at {(x, y)} in {w}x{h}")

    def bubble(self, bbox):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        canvas.bbox.return_value = bbox
        return bubbles, win, canvas

    @staticmethod
    def geometry(win):
        size, x, y = win.geometry.call_args.args[0].split("+")
        w, h = map(int, size.split("x"))
        return w, h, int(x), int(y)

    @patch("app.bubble_style.paint")
    def test_very_short_line_covers_all_of_it_and_none_of_the_name(self, paint):
        bubbles, win, canvas = self.bubble((7, 4, 49, 24))
        area = (436, 470, 1500, 620)
        bubbles.show([(("Hmm?", "hmm", 1), (*area, 438, 478, 492, 502), 20)])
        w, h, x, y = self.geometry(win)
        self.assertEqual(x, 436)
        self.assertGreaterEqual(x + w, 492 + 2)
        self.assertLessEqual(h, 34)
        self.assertLessEqual(abs((y + h / 2) - 490), 3)

    @patch("app.bubble_style.paint")
    def test_long_line_starts_at_its_first_letter_and_stays_inside_the_dialogue_area(self, paint):
        bubbles, win, canvas = self.bubble((7, 4, 700, 24))
        area = (380, 470, 1500, 620)
        text = "Whisky, brandy, rum...! Czym się trujesz? Bo ja zawsze wybieram to samo."
        bubbles.show([((text, "whiskybrandyrumwhatsyourpoison", 1), (*area, 382, 478, 1080, 502), 20)])
        w, h, x, y = self.geometry(win)
        self.assertEqual(x, 380)
        self.assertLessEqual(x + w, 1500)
        self.assertGreaterEqual(x + w, 1082)

    @patch("app.bubble_style.paint")
    def test_a_late_first_letter_widens_the_bubble_to_the_left_without_moving_the_text(self, paint):
        bubbles, win, canvas = self.bubble((7, 4, 49, 24))
        area = (420, 470, 1500, 620)
        bubbles.show([(("Hmm?", "hmm", .7), (*area, 448, 478, 492, 502), 20)])
        _, _, x0, _ = self.geometry(win)
        bubbles.show([(("Hmm?", "hmm", 1), (*area, 430, 478, 492, 502), 20)])
        w, h, x, y = self.geometry(win)
        self.assertEqual(x, 428)
        canvas.move.assert_called_once_with("translation", x0 - 428, 0)
        canvas.create_text.assert_called_once()

    @patch("app.bubble_style.paint")
    def test_corrected_shorter_line_gets_its_own_size(self, paint):
        bubbles, win, canvas = self.bubble((7, 4, 600, 24))
        area = (380, 470, 1500, 620)
        bubbles.show([(("Heh... Wiedziałem, że w końcu do mnie wrócisz, detektywie.", "hehiknewyoudcomebacktome", .2),
                       (*area, 382, 478, 450, 502), 20)])
        wide = self.geometry(win)[0]
        canvas.bbox.return_value = (7, 4, 140, 24)
        bubbles.show([(("Heh... Heh, heh heh...", "hehhehhehheh", 1), (*area, 382, 478, 560, 502), 20)])
        narrow, h, x, _ = self.geometry(win)
        self.assertLess(narrow, wide)
        self.assertEqual(x, 380)
        self.assertGreaterEqual(x + narrow, 562)

    @patch("app.bubble_style.paint")
    def test_one_line_keeps_its_place_and_wrapping_while_the_english_types_out(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        canvas.bbox.return_value = (20, 14, 300, 44)
        viewport = (240, 450, 1400, 620)
        text = "Nie mam pojęcia, o czym mówisz, ale chętnie posłucham."
        source = "ihavenoideawhatyouaretalkingaboutbutillgladlylisten"
        for fraction, right, bottom in ((.15, 470, 526), (.5, 760, 526), (.9, 1090, 526),
                                        (1, 1160, 526), (1, 1160, 560)):
            bubbles.show([((text, source, fraction), (*viewport, 400, 500, right, bottom), 20)])
        canvas.create_text.assert_called_once()
        canvas.itemconfigure.assert_not_called()
        self.assertEqual({c.args[1:] for c in canvas.coords.call_args_list}, {(9, 5)})
        places = {c.args[0].split("+", 1)[1] for c in win.geometry.call_args_list}
        sizes = [tuple(map(int, c.args[0].split("+")[0].split("x"))) for c in win.geometry.call_args_list]
        self.assertEqual(len(places), 1)
        self.assertGreaterEqual(sizes[0][0], 1160 - 398 + 4 - 4)
        self.assertEqual(sorted(sizes), sizes)

    @patch("app.bubble_style.paint")
    def test_growing_line_shows_full_text_in_one_geometry(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        canvas.bbox.return_value = (20, 14, 235, 44)
        viewport = (240, 450, 960, 600)
        text = "Poczekaj chwilę, proszę."
        for fraction, right, bottom in ((.1, 440, 526), (.4, 560, 526),
                                        (.8, 756, 526), (1, 800, 552)):
            box = (*viewport, 400, 500, right, bottom)
            bubbles.show([((text, "waitamomentplease", fraction), box, 20)])
        self.assertEqual([c.args[0] for c in win.geometry.call_args_list],
                         ["404x49+398+488", "406x68+398+488"])
        self.assertEqual(canvas.coords.call_args.args[1:], (9, 5))
        canvas.create_text.assert_called_once()
        self.assertEqual(canvas.create_text.call_args.kwargs["text"], text)
        canvas.itemconfigure.assert_not_called()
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
        bubbles.draw = Mock()
        for edge, top, end, fraction in [(480, 519, 570, .13), (493, 520, 800, .55),
                                          (96, 512, 980, .78), (487, 516, 1220, 1)]:
            box = (edge, top, 1519, 721, edge, 610, end, 661)
            bubbles.show([(("Kto ukradł srebro?", "whostolethesilver", fraction), box, 20)])
        bubbles.draw.assert_called_once()
        self.assertEqual(bubbles.shown[0][1][0],480)

    def test_quick_dialogue_shows_only_the_current_line(self):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.draw = Mock()
        box = (10, 30, 600, 240, 150, 100, 440, 130)
        for text, source in (("Zgadza się.", "thatsright"), ("Musimy iść.", "wemustgo"),
                             ("Szybko!", "hurry")):
            bubbles.show([((text, source, 1), box, 20)])
            self.assertEqual(bubbles.draw.call_args.args[2], text)
        bubbles.show([], at_once=True)
        win.withdraw.assert_called_once()
        self.assertEqual(bubbles.shown, [])
        bubbles.choices = (("Fabryka.", 550, 150, 140, 16),)
        bubbles.show([(("Fabryka.", "afactory", 1), box, 20)])
        self.assertEqual(bubbles.shown, [])

    def test_line_stays_for_its_reading_time_unless_replaced_or_a_menu_opens(self):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        bubbles.draw = Mock()
        canvas.bbox.return_value = (0, 0, 50, 20)
        box = (10, 30, 600, 240, 150, 100, 440, 130)
        short = [(("Szybko!", "hurry", 1), box, 20)]
        long = [(("Jesteś niesamowity… że tak wszystko połączyłeś. Nic dziwnego.", "amazing", 1), box, 20)]
        self.assertEqual(bubbles.reading_time("Szybko!"), subtitles.READ_MIN)
        self.assertEqual(bubbles.reading_time("x" * 400), subtitles.READ_MAX)
        clock = [100.0]
        with patch("app.subtitles.time.monotonic", side_effect=lambda: clock[0]):
            bubbles.show(short)
            clock[0] += .6
            bubbles.show([])
            self.assertEqual(bubbles.shown, short)
            win.withdraw.assert_not_called()
            clock[0] += .5
            bubbles.tick()
            win.withdraw.assert_not_called()
            clock[0] = 100 + subtitles.READ_MIN
            bubbles.tick()
            win.withdraw.assert_called_once()
            self.assertEqual(bubbles.shown, [])
            bubbles.show(short)
            bubbles.show([])
            bubbles.show(long)
            self.assertEqual(bubbles.draw.call_args.args[2], long[0][0][0])
            self.assertIsNone(bubbles.hide_at)
            bubbles.show([])
            self.assertEqual(bubbles.hide_at, clock[0] + bubbles.reading_time(long[0][0][0]))
            bubbles.show_choices((("Fabryka.", 550, 150, 140, 16),))
            self.assertEqual(bubbles.shown, [])
            bubbles.show_choices(())
            bubbles.show(short)
            bubbles.show([], at_once=True)
            self.assertEqual(bubbles.shown, [])
            clock[0] += 1
            bubbles.show(short)
            clock[0] += 10
            bubbles.show([])
            self.assertEqual(bubbles.shown, [])

    @patch("app.bubble_style.paint")
    def test_growing_ocr_matches_do_not_move_window(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        for i, src in enumerate(("master", "masterdetective", "masterdetectivewhat", "masterdetectivewhatdoes")):
            canvas.bbox.return_value = (20, 14, 150 + 85*i, 45)
            left = 400 + i*30
            box = (left, 490, 1300, 710, left, 550, left+140+i*65, 575)
            bubbles.show([(("Tak " + src, src, 1), box, 20)])
        self.assertEqual(win.geometry.call_count,4)
        self.assertEqual({call.args[0].split("+",1)[1] for call in win.geometry.call_args_list}, {"400+537"})

    @patch("app.bubble_style.paint")
    def test_new_partial_dialogue_uses_its_own_speaker_boundary(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        canvas.bbox.return_value = (10, 5, 490, 38)
        for left, text, src in ((333, "Poprzednia kwestia", "previousline"),
                                (301, "W fabryce utworzono przychodnię.", "thefactory")):
            box = (left, 490, 1400, 710, left, 550, 950, 575)
            bubbles.show([((text, src, .5), box, 20)])
            self.assertEqual(bubbles.last_bounds[0], left)

    @patch("app.bubble_style.paint")
    def test_partial_speech_reserves_only_its_length_and_wraps(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        win, canvas = Mock(), Mock()
        bubbles.make = Mock(return_value=(win, canvas))
        canvas.bbox.return_value = (9, 5, 300, 30)
        box = (420, 600, 1650, 760, 420, 640, 520, 665)
        bubbles.show([(("(Ma nadzieję, że pociąg pomoże…)", "hehopes", .25), box, 20)])
        self.assertEqual(win.geometry.call_args.args[0], "404x35+420+635")
        self.assertEqual(canvas.create_text.call_args.kwargs["width"], 480-18)
        bubbles.show([(("(Ma nadzieję, że pociąg pomoże…)", "hehopes", 1), (*box[:6], 900, 665), 20)])
        self.assertEqual(win.geometry.call_args.args[0], "484x35+420+635")

    def test_no_long_paragraph_above_new_question(self):
        with patch("sys.platform","win32"):
            bubbles = subtitles.Bubbles(Mock(),"Sans")
        bubbles.make = Mock(return_value=(Mock(),Mock()))
        bubbles.draw = Mock()
        box = (0,0,1000,220,100,80,900,165)
        bubbles.show([(("Jednak w firmie obowiązuje surowy zakaz wynoszenia Silverium z fabryki.",
                        "howeverthecompany",1),box,22)])
        bubbles.show([(("Jak więc wydobyły Silverium?", "sohow",1),box,22)])
        self.assertEqual(bubbles.draw.call_args.args[2],"Jak więc wydobyły Silverium?")

    @patch("app.bubble_style.paint")
    def test_two_silverium_options_are_independent_of_question(self, paint):
        with patch("sys.platform", "win32"):
            bubbles = subtitles.Bubbles(Mock(), "Sans")
        windows = [(Mock(),Mock()) for _ in range(3)]
        for win, canvas in windows:
            canvas.bbox.return_value = (4,2,172,23)
        bubbles.make = Mock(side_effect=windows)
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
