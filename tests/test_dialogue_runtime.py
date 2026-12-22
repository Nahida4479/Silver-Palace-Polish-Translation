import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from app import core, game_process, subtitles
from common import config, gamepak
from common.dialogue import index_rows


class DialogueRuntimeTest(unittest.TestCase):
    def test_owner_and_title(self):
        self.assertFalse(subtitles.GameWindow.is_game("Silver Palace Polish Translation"))
        for image in ("firefox.exe", "steam.exe", "SilverPalaceLauncher.exe"):
            self.assertFalse(game_process.matches(image))
        self.assertTrue(game_process.matches(r"Z:\Games\SilverPalace\Binaries\Win64\SilverPalace-Win64-Shipping.exe"))
        self.assertTrue(game_process.matches("Z:/Games/Client/Binaries/Win64/Client-Win64-Shipping.exe", Path("/Games/Client")))
        self.assertFalse(game_process.matches("Z:/Other/Binaries/Win64/Other-Win64-Shipping.exe", Path("/Games/Client")))
        output = "Silver Palace\n42\nWINDOW=9\nX=12\nY=20\nWIDTH=640\nHEIGHT=480"
        with patch("subprocess.run", return_value=Mock(returncode=0, stdout=output)), \
                patch.object(game_process, "owns_game", side_effect=[False, True]) as check:
            game = subtitles.GameWindow()
            self.assertFalse(game.linux())
            self.assertEqual(game.linux(), (12, 20, 640, 480))
            check.assert_called_with(42, None)

    def test_gamescope_window_counts_when_it_runs_the_game(self):
        output = "gamescope\n77\nWINDOW=5\nX=0\nY=0\nWIDTH=1920\nHEIGHT=1080"
        with patch("subprocess.run", return_value=Mock(returncode=0, stdout=output)), \
                patch.object(game_process, "is_gamescope", return_value=True), \
                patch.object(game_process, "runs_game_under", side_effect=[False, True]) as tree:
            game = subtitles.GameWindow()
            self.assertFalse(game.linux())
            self.assertFalse(game.linux())
            game.scope = None
            self.assertEqual(game.linux(), (0, 0, 1920, 1080))
            self.assertEqual(game.window, 5)
            tree.assert_called_with(77, None)
        with patch("subprocess.run", return_value=Mock(returncode=0, stdout=output.replace("gamescope", "Firefox"))), \
                patch.object(game_process, "is_gamescope", return_value=False):
            self.assertFalse(subtitles.GameWindow().linux())

    def test_process_tree_finds_game_below_gamescope(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            for pid, parent in ((10, 1), (11, 10), (12, 11), (20, 1)):
                (proc / str(pid)).mkdir()
                (proc / str(pid) / "stat").write_text(f"{pid} (x y) S {parent} 0 0")
            images = {11: "/usr/bin/python3", 12: r"Z:\Games\SilverPalace\Binaries\Win64\SilverPalace-Win64-Shipping.exe",
                      20: "/usr/bin/bash"}
            real = Path
            with patch.object(game_process, "Path", side_effect=lambda p, *a: real(tmp) if p == "/proc" else real(p, *a)), \
                    patch.object(game_process, "linux_image", side_effect=lambda pid: images[pid]):
                self.assertTrue(game_process.runs_game_under(10))
                self.assertFalse(game_process.runs_game_under(20))

    def test_game_in_wayland_gamescope_is_read_from_its_screen(self):
        failed = Mock(returncode=1, stdout="", stderr="XGetWindowProperty[_NET_ACTIVE_WINDOW] failed")
        options = ["-W", "1920", "-H", "1080", "-w", "2560", "-h", "1440", "-f"]
        with patch("subprocess.run", return_value=failed), \
                patch.object(game_process, "gamescope_game", side_effect=[None, 40]) as search, \
                patch.object(game_process, "gamescope_options", return_value=options), \
                patch.object(subtitles.window_capture, "screen_for", return_value=(0, 0, 1920, 1080)) as screen:
            game = subtitles.GameWindow()
            self.assertFalse(game.linux())
            self.assertIsNone(game.nested)
            self.assertFalse(game.linux())
            self.assertEqual(search.call_count, 1)
            game.nested_checked = None
            self.assertEqual(game.linux(), (0, 0, 1920, 1080))
            self.assertEqual((game.nested, game.window), (40, ("gamescope", 40)))
            screen.assert_called_with(1920, 1080)
        output = "Firefox\n77\nWINDOW=5\nX=0\nY=0\nWIDTH=1920\nHEIGHT=1080"
        with patch("subprocess.run", return_value=Mock(returncode=0, stdout=output)), \
                patch.object(game_process, "is_gamescope", return_value=False):
            self.assertFalse(game.linux())
            self.assertIsNone(game.nested)
        with patch("subprocess.run", return_value=failed):
            self.assertEqual(game.linux(), (0, 0, 1920, 1080))
            self.assertEqual((game.nested, game.window), (40, ("gamescope", 40)))

    def test_wayland_window_in_front_of_gamescope_hides_the_subtitles(self):
        from app import wayland_focus
        failed = Mock(returncode=1, stdout="", stderr="XGetWindowProperty[_NET_ACTIVE_WINDOW] failed")
        options = ["-W", "1920", "-H", "1080", "-f"]
        with patch("subprocess.run", return_value=failed), \
                patch.object(game_process, "gamescope_game", return_value=40), \
                patch.object(game_process, "gamescope_options", return_value=options), \
                patch.object(game_process, "is_gamescope", side_effect=lambda pid: pid == 40), \
                patch.object(game_process, "runs_game_under", return_value=True), \
                patch.object(game_process, "describe", return_value="konsole"), \
                patch.object(subtitles.window_capture, "screen_for", return_value=(0, 0, 1920, 1080)), \
                patch.object(wayland_focus.Focus, "active") as active:
            game = subtitles.GameWindow()
            for pid, expected in ((40, (0, 0, 1920, 1080)), (77, False), (0, False), (None, (0, 0, 1920, 1080)),
                                  (40, (0, 0, 1920, 1080))):
                active.return_value = pid
                self.assertEqual(game.linux(), expected, f"window in front: {pid}")

    def test_wayland_focus_reports_from_kwin_hyprland_and_sway(self):
        from app import wayland_focus
        focus = wayland_focus.Focus()
        focus.read("ready\n")
        self.assertFalse(focus.known)
        focus.read("4242\tSilver Palace\n")
        self.assertEqual((focus.pid, focus.known), (4242, True))
        focus.read("0\t\n")
        self.assertEqual(focus.pid, 0)
        with patch("subprocess.run", return_value=Mock(stdout='{"pid": 99, "class": "gamescope"}')):
            self.assertEqual(wayland_focus.Focus.hyprland(), 99)
        tree = {"nodes": [{"nodes": [{"focused": False, "pid": 1}, {"focused": True, "pid": 55}]}], "floating_nodes": []}
        with patch("subprocess.run", return_value=Mock(stdout=json.dumps(tree))):
            self.assertEqual(wayland_focus.Focus.sway(), 55)
        with patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": "GNOME"}, clear=False):
            for name in ("HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK"):
                os.environ.pop(name, None)
            self.assertIsNone(wayland_focus.Focus().active())

    def test_gamescope_without_fullscreen_flag_uses_matching_or_primary_monitor(self):
        failed = Mock(returncode=1, stdout="", stderr="")
        with patch("subprocess.run", return_value=failed), \
                patch.object(game_process, "gamescope_game", return_value=40), \
                patch.object(game_process, "gamescope_options", return_value=["-w", "2560", "-h", "1440"]), \
                patch.object(subtitles.window_capture, "screen_for", return_value=(0, 0, 1920, 1080)) as screen:
            self.assertEqual(subtitles.GameWindow().linux(), (0, 0, 1920, 1080))
            screen.assert_called_with(None, None)
        with patch("subprocess.run", return_value=failed), \
                patch.object(game_process, "gamescope_game", return_value=40), \
                patch.object(game_process, "gamescope_options", return_value=[]), \
                patch.object(subtitles.window_capture, "screen_for", return_value=None):
            self.assertFalse(subtitles.GameWindow().linux())

    def test_gamescope_options_and_game_below_it(self):
        self.assertEqual(game_process.gamescope_output(["-W", "1920", "--output-height=1080", "-f"]), (True, 1920, 1080))
        self.assertEqual(game_process.gamescope_output(["-w", "2560", "-h", "1440"]), (False, None, None))
        self.assertEqual(game_process.gamescope_output(["-fW1920", "-H", "1080", "--backend", "sdl"]), (True, 1920, 1080))
        self.assertEqual(game_process.gamescope_output(["-W", "-f", "-bH1080"]), (False, None, 1080))
        self.assertEqual(game_process.gamescope_output(["--output-width", "1920", "--fullscreen"]), (True, 1920, None))
        tree = {10: 1, 11: 10, 12: 11, 13: 12, 20: 1, 21: 20}
        images = {13: r"Z:\Games\SilverPalace\Binaries\Win64\SilverPalace-Win64-Shipping.exe", 21: "SilverPalace.exe"}
        with patch.object(game_process, "process_tree", return_value=tree), \
                patch.object(game_process, "linux_image", side_effect=lambda pid: images.get(pid, "/usr/bin/x")), \
                patch.object(game_process, "is_gamescope", side_effect=lambda pid: pid == 11):
            self.assertEqual(game_process.gamescope_game(), 11)
        with patch.object(game_process, "process_tree", return_value={20: 1, 21: 20}), \
                patch.object(game_process, "linux_image", side_effect=lambda pid: images.get(pid, "/usr/bin/x")), \
                patch.object(game_process, "is_gamescope", return_value=False):
            self.assertIsNone(game_process.gamescope_game())

    def test_gamescope_reaper_is_not_gamescope(self):
        tree = {10: 1, 11: 10, 12: 11, 13: 12}
        exes = {10: "/usr/bin/gamescope", 11: "/usr/bin/gamescopereaper", 12: "/usr/bin/python3",
                13: "/games/SilverPalace-Win64-Shipping.exe"}
        with patch.object(game_process, "process_tree", return_value=tree), \
                patch.object(game_process, "linux_image", side_effect=lambda pid: exes[pid]), \
                patch.object(game_process.os, "readlink", side_effect=lambda path: exes[int(path.split("/")[2])]):
            self.assertTrue(game_process.is_gamescope(10))
            self.assertFalse(game_process.is_gamescope(11))
            self.assertEqual(game_process.gamescope_game(), 10)

    def test_monitor_and_pipewire_node_of_gamescope(self):
        from app import window_capture
        xrandr = "Monitors: 2\n 0: +HDMI-A-1 1920/527x1080/296+2560+0  HDMI-A-1\n 1: +*DP-1 2560/597x1440/336+0+0  DP-1\n"
        with patch.object(window_capture.subprocess, "run", return_value=Mock(stdout=xrandr)):
            self.assertEqual(window_capture.screen_for(1920, 1080), (2560, 0, 1920, 1080))
            self.assertEqual(window_capture.screen_for(1280, 800), (0, 0, 2560, 1440))
            self.assertEqual(window_capture.screen_for(None, None), (0, 0, 2560, 1440))
        dump = json.dumps([
            {"id": 30, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": "gamescope", "media.class": "Video/Source", "client.id": 31}}},
            {"id": 31, "type": "PipeWire:Interface:Client", "info": {"props": {"application.process.id": 900}}},
            {"id": 40, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": "gamescope", "media.class": "Video/Source", "client.id": 41}}},
            {"id": 41, "type": "PipeWire:Interface:Client", "info": {"props": {"application.process.id": 40}}},
        ])
        with patch.object(window_capture.subprocess, "run", return_value=Mock(stdout=dump)):
            self.assertEqual(window_capture.gamescope_node(40), 40)
            self.assertIsNone(window_capture.gamescope_node(7))
        with patch.object(window_capture.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(window_capture.gamescope_node(40))
            self.assertEqual(window_capture.monitors(), [])

    def test_gamescope_picture_comes_from_its_pipewire_node(self):
        reader = subtitles.Reader(None, lambda r: None, lambda e: None)
        reader.game.nested, reader.game.window = 40, ("gamescope", 40)
        frame = np.zeros((10, 10, 4), np.uint8)
        portal = Mock(window=("gamescope", 40), size=(1920, 1080))
        portal.grab.return_value = frame
        with patch("sys.platform", "linux"), \
                patch.object(subtitles.window_capture, "gamescope_node", return_value=None), \
                patch.object(subtitles.window_capture, "Portal", return_value=portal) as made, \
                patch.object(subtitles.window_capture, "Composite") as composite, \
                patch.object(reader.game, "poll", return_value=(0, 0, 1920, 1080)):
            reader.active_window = reader.game.window
            result = reader.grab(None, (0, 0, 1920, 1080))
        self.assertIs(result[0], frame)
        self.assertEqual(made.call_args.args[0], ("gamescope", 40))
        self.assertEqual(made.call_args.args[-1], "gamescope")
        composite.assert_not_called()

    def test_missing_gstreamer_parts_are_named(self):
        from app import window_capture
        portal = window_capture.Portal.__new__(window_capture.Portal)
        portal.node = 40
        self.assertIn("gst-plugin-pipewire", portal.missing('no element "pipewiresrc"'))
        self.assertIn("python-gobject", portal.missing("No module named 'gi'"))
        portal.node = None
        self.assertEqual(portal.missing("x"), "PipeWire: x")

    def test_short_and_partial_lines(self):
        matcher = subtitles.Matcher([("Seriously?", "Serio?"), ("Go home now!", "Wracaj do domu!"),
                                     ("Run outside.", "Biegnij na zewnątrz."), ("…", "…")])
        self.assertEqual(matcher.find("Seriously?")[0], "Serio?")
        self.assertEqual(matcher.find("…")[0], "…")
        names = subtitles.Matcher([("{SecondPlayerName}", "{SecondPlayerName}")])
        self.assertTrue(next(iter(names.exact.values())).startswith(subtitles.MISSING))
        self.assertTrue(matcher.find("Go")[3])
        self.assertEqual(matcher.find("Go")[0], "Wracaj do domu!")
        self.assertIsNone(subtitles.Matcher([("Go home", "Do domu"), ("Go away", "Idź")]).find("Go"))

    def test_variant_and_downloaded_index_without_game(self):
        table = "c_scenario_test_en"
        rows = [{"namespace": table, "key": "1", "source_crc": 23, "source": "Seriously?"}]
        payload = {"tables": {table: {"1": [23, "Serio?"]}}, "female": {table: {"1": "Naprawdę?"}},
                   "ocr": dict(index_rows(rows))}
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "bundle_path", return_value=Path(tmp)/"test.json"), \
                patch.object(gamepak, "english_texts", side_effect=OSError("PAK")) as read, \
                patch.object(core, "female_player", side_effect=[False, True]):
            core.bundle_path().write_text(json.dumps(payload))
            self.assertEqual(core.subtitle_pairs(), [("seriously", "Serio?")])
            self.assertEqual(core.subtitle_pairs(), [("seriously", "Naprawdę?")])
            read.assert_not_called()

    def test_chapter_one_choices_do_not_enter_speech_index(self):
        table = "c_scenario_chapter001_en"
        payload = {"tables": {table: {
            "1330187013": [977045220, "Dziękujemy za wszystko."],
            "1330187801": [3642326713, "Zaproś."],
            "1330187802": [1843456434, "Wyrazić wątpliwości."],
        }}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "bundle_path", return_value=Path(tmp)/"test.json"), \
                patch.object(core, "female_player", return_value=False):
            core.bundle_path().write_text(json.dumps(payload))
            choices = []
            pairs = core.subtitle_pairs(choices)
            self.assertEqual([pl for _, pl in choices], ["Zaproś.", "Wyrazić wątpliwości."])
            self.assertEqual([pl for _, pl in pairs], ["Dziękujemy za wszystko."])

    def test_cache_invalidated_on_change(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "game_keys", return_value=[]), \
                patch.object(gamepak, "english_texts", return_value={("c_scenario_en", 1): "Hi!"}) as extract:
            paks = Path(tmp)/"Content"/"Paks"
            paks.mkdir(parents=True)
            file = paks/"pakchunk1-EnglishText-WindowsClient.pak"
            file.write_bytes(b"a")
            core.game_sources(paks)
            core.game_sources(paks)
            self.assertEqual(extract.call_count, 1)
            file.write_bytes(b"abc")
            core.game_sources(paks)
            self.assertEqual(extract.call_count, 2)

    def test_queued_retry_is_not_marked_sent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "state_file", return_value=Path(tmp)/"state.json"), \
                patch.object(config, "SERVER_URL", "https://example.test"), \
                patch.object(core, "find_missing", return_value=("1", [{"hash": "a"}, {"hash": "b"}])), \
                patch.object(core, "api", return_value={"accepted": 1, "retry": ["b"]}):
            self.assertEqual(core.submit_missing(Path("."), lambda _: None), 1)
            self.assertEqual(core.load_state()["submitted"], ["a"])
            self.assertEqual(core.load_state()["unsent"], 1)

    def test_read_error_skips_upload(self):
        with patch.object(config, "SERVER_URL", "https://example.test"), patch.object(core, "load_state", return_value={}), \
                patch.object(core, "load_tables", return_value={}), patch.object(core, "game_sources", side_effect=OSError()), \
                patch.object(core, "api") as send:
            with self.assertRaises(core.SourceUnavailable):
                core.submit_missing(Path("."), lambda _: None)
            send.assert_not_called()


class PlayerNameTest(unittest.TestCase):
    def test_line_with_typed_player_name_is_translated_with_names(self):
        source = "so answer me this why do you wish to place a grave for yourself and"
        pl = "{PlayerName}, powiedz mi więc: dlaczego chcesz postawić nagrobek dla siebie i {SecondPlayerName}?"
        line = "So, Nahida4479, answer me this: why do you wish to place a grave for yourself and Munin?"
        matcher = subtitles.Matcher([(source, pl), ("hello there", "Cześć.")])
        self.assertEqual(matcher.find(line)[0],
                         "Nahida4479, powiedz mi więc: dlaczego chcesz postawić nagrobek dla siebie i Munin?")
        self.assertEqual(matcher.find("So, Nahida4479, answer me this", early=True)[0][:10], "Nahida4479")
        self.assertEqual(matcher.find("Hello there.")[0], "Cześć.")
        female = subtitles.Matcher([(source, pl)], female=True)
        self.assertEqual(female.find(line.replace("Nahida4479", "Ola").replace("Munin", "Hugin"))[0],
                         "Ola, powiedz mi więc: dlaczego chcesz postawić nagrobek dla siebie i Hugin?")
        unknown = subtitles.Matcher([("hi there my friend", "<PlayerName>, cześć!")])
        self.assertEqual(unknown.find("Hi there my friend")[0], "…, cześć!")


class TranslationGenderTest(unittest.TestCase):
    def test_spaced_polish_gender_marker_is_resolved(self):
        from common.dialogue import clean
        text = "{PlayerGender} | płeć (Ona, On) nie chciała, żebym ci to powiedział."
        self.assertEqual(clean(text), "Ona nie chciała, żebym ci to powiedział.")
        self.assertEqual(clean("{PlayerGender}|gender (twoja siostra, twój brat)", True), "twój brat")
        self.assertEqual(clean("{SecondPlayerGender}|gender(bracie,siostro)"), "siostro")
        self.assertEqual(clean("Wiesz, <Gender M={musiała} F={musiał}> oddać krew.", True), "Wiesz, musiał oddać krew.")

    def test_translations_have_no_english_or_slash_gender_forms(self):
        import csv
        import re
        root = Path(__file__).resolve().parent.parent / "data"
        english = re.compile(r"\b(?:she|he|her|him|his|hers|herself|himself|sir|ma'am|madam|fellow|lass|brother|sister)\b", re.I)
        slash = re.compile(r"[^\W\d_]+/[^\W\d_]+|\b[^\W\d_]+\((?:a|ła|am|e|aś|eś)\)")
        raw = re.compile(r"\{\w*Gender\}(?!\|gender\()|płeć\s*\(")
        option = re.compile(r"\{\w*Gender\}\|gender\(([^()]*)\)|<Gender\s+M=\{([^{}]*)\}\s+F=\{([^{}]*)\}>")
        for name in ("pl.csv", "pl_kobieta.csv"):
            with open(root / name, encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    text = row["text"]
                    self.assertIsNone(raw.search(text), (name, row["hash"], text))
                    self.assertIsNone(slash.search(text), (name, row["hash"], text))
                    for match in option.finditer(text):
                        for part in filter(None, match.groups()):
                            self.assertIsNone(english.search(part), (name, row["hash"], text))


try:
    import rapidfuzz
except ImportError:
    rapidfuzz = None


class EarlyMatchTest(unittest.TestCase):
    LINES = [("Master's face when I first saw his body.", "Twarz Mistrza..."),
             ("Very well.", "Dobrze."),
             ("Ah.", "Ach."),
             ("Very well, name your price, no matter the amount.", "Dobrze, podaj cenę, bez względu na kwotę."),
             ("Frankly, it's something I've tried to make myself forget.", "Szczerze mówiąc, to coś, czego starałam się zapomnieć."),
             ("Fine. If you insist, then... I remember it, yes.", "Dobrze. Jeśli nalegasz...")]
    IDS = [f"c_scenario_a:133127100{i}" for i in range(1, 7)]

    def matcher(self, after):
        from common.dialogue import key
        m = subtitles.Matcher(self.LINES, ids=self.IDS)
        m.cursor = m.pos[key(after)]
        return m

    def test_short_line_that_begins_the_next_line_waits_for_the_rest(self):
        m = self.matcher("Ah.")
        self.assertEqual(m.find("Very well", early=True)[0], "Dobrze, podaj cenę, bez względu na kwotę.")
        m = self.matcher("Master's face when I first saw his body.")
        self.assertEqual(m.find("Very well", early=True)[0], "Dobrze.")

    @unittest.skipUnless(rapidfuzz, "rapidfuzz is not installed")
    def test_misread_first_words_still_match_early(self):
        m = self.matcher("Ah.")
        hit = m.find("Franklv, it's something", early=True, spoken=True)
        self.assertIsNotNone(hit)
        self.assertTrue(hit[0].startswith("Szczerze"))
        m.cursor = -1
        hit = m.find("Franklv, it's something I've", early=True, spoken=True)
        self.assertTrue(hit and hit[0].startswith("Szczerze"))
