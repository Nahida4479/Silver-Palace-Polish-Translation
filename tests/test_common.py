import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from common import gamepak, tabledata
from common.data import from_xml, needs_translation, string_hash, to_xml, tokens
from scripts.build_pak import build, entries, merge
from scripts.translate import import_manual

class TableDataTest(unittest.TestCase):
    def test_round_trip(self):
        items = [(1, "Zażółć {0} <Highlight>gęślą</>"), (300000000, None), (7, "")]
        data = tabledata.write(b'syntax = "proto2";', items)
        self.assertEqual(tabledata.read(data), (b'syntax = "proto2";', items))

    def test_rejects_truncated(self):
        with self.assertRaises(ValueError):
            tabledata.read(tabledata.write(b"x", [(1, "abc")])[:-2])


class GamePakTest(unittest.TestCase):
    def test_newest_patch_wins_and_keys_are_tried(self):
        with tempfile.TemporaryDirectory() as tmp:
            paks = Path(tmp) / "SilverPalace" / "Content" / "Paks"
            patch = paks.parent.parent / "Saved" / "Paks" / "BaseResource"
            paks.mkdir(parents=True)
            patch.mkdir(parents=True)
            old = paks / "pakchunk0-BaseTableData-WindowsClient.pak"
            new = patch / "pakchunk0-Base-Ini-WindowsClient_21_P.pak"
            old.write_bytes(tabledata.write(b"s", [(1, "Old"), (2, "Two")]))
            new.write_bytes(tabledata.write(b"s", [(1, "New")]))
            (paks / "pakchunk0-Project-WindowsClient.pak").write_bytes(b"")

            def fake_repak(command, pak, *rest, key=""):
                if Path(pak) == new and key != "0xK":  # indeks jawny, dane zaszyfrowane
                    if command == "get":
                        raise subprocess.CalledProcessError(1, "repak")
                return b"X/c_en.data\nX/c_de.data\n" if command == "list" else Path(pak).read_bytes()

            with mock.patch.object(gamepak, "repak", fake_repak):
                self.assertEqual(gamepak.english_texts(paks, ["0xK"]), {("c_en", 1): "New", ("c_en", 2): "Two"})

    def test_bundle_validation(self):
        self.assertEqual(gamepak.load_bundle(b'{"tables": {"c_en": {"5": [1, "x"]}}}'), {"c_en": {"5": [1, "x"]}})
        for bad in [b'{"tables": {"../x": {}}}', b'{"tables": {"c_en": {"a": [1, "x"]}}}', b'{"tables": {"c_en": {"5": ["1", "x"]}}}', b"[]"]:
            with self.assertRaises(ValueError):
                gamepak.load_bundle(bad)

    def test_rejects_unknown_table_layout(self):
        item = tabledata.blob(1, b"\x08\x01" + tabledata.blob(2, b"x") + tabledata.blob(3, b"y"))
        with self.assertRaises(ValueError):
            tabledata.read(tabledata.blob(1, b"s") + tabledata.blob(2, item))


class SubtitlesTest(unittest.TestCase):
    def test_clean(self):
        from app.subtitles import clean
        spaced = '<InputTypeOnly Type="Keyboard">C  L  I  C  K     T  O</InputTypeOnly><InputTypeOnly Type="Touch">T  A  P</InputTypeOnly>'
        self.assertEqual(clean(spaced), "CLICK TO")
        self.assertEqual(clean("Hi {PlayerGender}|gender(Sir,Madam), <Highlight>{0}</> left"), "Hi Sir, … left")
        self.assertEqual(clean("Knowing {PlayerGender}|(her,him), I know"), "Knowing her, I know")

    def test_matcher(self):
        from app.subtitles import Matcher
        m = Matcher([("Server Selection", "Wybór serwera"), ("OK", "OK"), ("Confirm.", "Potwierdź."), ("You found the hidden key in the old library.", "Znalazłeś ukryty klucz w starej bibliotece.")])
        box = (10, 20, 110, 40)
        self.assertEqual(m.translate([("Server Selection", box)]), [("Wybór serwera", box, 20)])
        self.assertEqual(m.translate([("Server Selecti0n", box)])[0][0], "Wybór serwera")  # błąd OCR
        two = m.translate([("You found the hidden", (10, 100, 300, 130)), ("key in the old library.", (12, 135, 280, 165))])
        self.assertEqual(two, [("Znalazłeś ukryty klucz w starej bibliotece.", (10, 100, 300, 165), 30)])  # chmurka na oba wiersze
        self.assertEqual(m.translate([("OK", box), ("Europe", box), ("Confirm", box)]), [])  # jedno słowo i nieznane: nic


class TextTest(unittest.TestCase):
    def test_xml_roundtrip(self):
        text = "Press <Key>{0}</> & get {Count} items\nnow"
        self.assertEqual(from_xml(to_xml(text)), text)
        self.assertEqual(to_xml("{0}"), "<x>{0}</x>")

    def test_tokens(self):
        self.assertEqual(tokens("Hi {Name}, <b>x</>"), tokens("Cześć <b>x</> {Name}"))
        self.assertNotEqual(tokens("{A}"), tokens("{B}"))
        self.assertFalse(needs_translation("{0} / 100"))
        self.assertTrue(needs_translation("Level {0}"))

    def test_hash(self):
        h = string_hash("ns", "k", 1, "src")
        self.assertEqual(len(h), 64)
        self.assertNotEqual(h, string_hash("ns", "k", 2, "src"))


class BuildTest(unittest.TestCase):
    def test_merge_and_overrides(self):
        old = [{"hash": "a" * 64, "namespace": "UI", "key": "Start", "source_crc": "1", "text": "Stare"}]
        new = [{"hash": "b" * 64, "namespace": "UI", "key": "Start", "source_crc": 2, "text": "Nowe"}]
        rows, acked = merge(old, new)
        self.assertEqual(acked, ["b" * 64])
        self.assertEqual(entries(rows, [{"hash": "b" * 64, "text": "Ręczne"}]), [("UI", "Start", 2, "Ręczne")])

    def test_import_manual(self):
        en = [{"hash": "a" * 64, "namespace": "UI", "key": "Hi", "source_crc": "7", "source": "Hello {Name}"}]
        manual = [
            {"hash": "a" * 64, "text": "Cześć {Name}"},
            {"hash": "b" * 64, "text": "Nieznany"},
        ]
        rows, added, bad = import_manual(en, [], manual)
        self.assertEqual((added, bad), (1, ["b" * 64]))
        self.assertEqual(rows[0]["text"], "Cześć {Name}")
        self.assertEqual(import_manual(en, [], [{"hash": "a" * 64, "text": "Cześć"}])[1], 0)

    def test_build_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            build([("c_en", "7", 123, "Witaj")], Path(tmp))
            bundle = json.loads((Path(tmp) / "Spolszczenie.json").read_text(encoding="utf-8"))
        self.assertEqual(bundle, {"tables": {"c_en": {"7": [123, "Witaj"]}}})

    def test_merge_rejects_bad_rows(self):
        with self.assertRaises(ValueError):
            merge([], [{"hash": "zz", "namespace": "", "key": "k", "source_crc": 1, "text": "x"}])


if __name__ == "__main__":
    unittest.main()
