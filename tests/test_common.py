import io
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
                if Path(pak) == new and key != "0xK":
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
        self.assertEqual(clean("Hi {PlayerGender}|gender(Sir,Madam)", female=True), "Hi Madam")
        self.assertEqual(clean("Mój {SecondPlayerGender}|gender(brat,siostra)"), "Mój siostra")
        self.assertEqual(clean("Mój {SecondPlayerGender}|gender(brat,siostra)", female=True), "Mój brat")
        self.assertEqual(clean("Tak, <Gender M={proszę pana} F={proszę pani}>.", female=True), "Tak, proszę pani.")
        self.assertEqual(clean("{PlayerGender}|gender(on,ona,ono) wie"), "on wie")

    def test_reader_skips_still_frames(self):
        import numpy as np
        from PIL import Image, ImageDraw
        from app.subtitles import Reader
        rng = np.random.default_rng(0)
        base = Image.fromarray(rng.integers(40, 200, (540, 960, 3), dtype=np.uint8))
        noisy = Image.fromarray(np.clip(np.asarray(base, dtype=np.int16) + rng.integers(-3, 4, (540, 960, 3)), 0, 255).astype(np.uint8))
        text = base.copy()
        ImageDraw.Draw(text).text((300, 450), "A new line of dialogue appears here", fill="white", font_size=28)
        arr = np.asarray
        self.assertFalse(Reader.changed(Reader.thumb(arr(base)), Reader.thumb(arr(noisy))))
        self.assertTrue(Reader.changed(Reader.thumb(arr(base)), Reader.thumb(arr(text))))
        self.assertTrue(Reader.changed(None, Reader.thumb(arr(base))))

    def test_matcher(self):
        from app.subtitles import Matcher
        m = Matcher([("Server Selection", "Wybór serwera"), ("OK", "OK"), ("Confirm.", "Potwierdź."), ("You found the hidden key in the old library.", "Znalazłeś ukryty klucz w starej bibliotece.")])
        box = (10, 20, 110, 40)
        self.assertEqual(m.translate([("Server Selection", box)]), [("Wybór serwera", box, 20)])
        self.assertEqual(m.translate([("Server Selecti0n", box)])[0][0], "Wybór serwera")
        two = m.translate([("You found the hidden", (10, 100, 300, 130)), ("key in the old library.", (12, 135, 280, 165))])
        self.assertEqual(two, [("Znalazłeś ukryty klucz w starej bibliotece.", (10, 100, 300, 165), 30)])
        self.assertEqual(m.translate([("OK", box), ("Europe", box), ("Confirm", box)]),
                         [("OK", box, 20), ("Potwierdź.", box, 20)])
        missing = Matcher([("Not translated yet, sorry.", None)]).translate([("Not translated yet, sorry.", box)])
        self.assertEqual(missing[0][0], "\0Not translated yet, sorry.")

    def test_matcher_predicts_next_line(self):
        from app.subtitles import Matcher
        m = Matcher([("Hello there, traveler.", "Witaj, podróżniku."), ("Welcome to the palace tonight.", "Witaj w pałacu tej nocy."),
                     ("Where did you come from?", "Skąd przybywasz?"), ("Never mind that now.", "Nieważne.")])
        box = (10, 20, 110, 40)
        self.assertEqual(m.translate([("Welcome to", box)]), [])
        self.assertEqual(m.translate([("Hello there, traveler.", box)])[0][0], "Witaj, podróżniku.")
        typed = m.translate([("Welcome to the", box)], span=(0, 500))
        self.assertEqual(typed, [("Witaj w pałacu tej nocy.", (10, 20, 500, 40), 20)])
        self.assertEqual(m.translate([("Where d", box)])[0][0], "Skąd przybywasz?")
        self.assertEqual(m.translate([("Hell", box)]), [])

    def test_lines_offset(self):
        from app.subtitles import Reader
        result = [([[0, 0], [100, 0], [100, 20], [0, 20]], "Narrator|Hi: Hello there", 0.9)]
        text, box = Reader.lines(result, 10, 500)[0]
        self.assertEqual(text, "Hello there")
        self.assertEqual((box[1], box[3]), (500, 520))
        self.assertEqual(Reader.lines(None), [])

    def test_game_window_title(self):
        from app.subtitles import GameWindow
        self.assertTrue(GameWindow.is_game("Silver Palace  "))
        self.assertFalse(GameWindow.is_game("Spolszczenie Silver Palace"))
        self.assertFalse(GameWindow.is_game("Chrome"))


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

    def test_docx_export_import(self):
        from scripts.translate import export, read_manual
        en = [{"hash": c * 64, "namespace": ns, "key": k, "source_crc": "1", "source": src}
              for c, ns, k, src in [("a", "c_en", "1", "Hello\nworld"), ("b", "c_scenario_chapter001_en", "2", "Story line"), ("c", "c_en", "3", "Done")]]
        with tempfile.TemporaryDirectory() as tmp:
            export(en, [{"namespace": "c_en", "key": "3", "hash": "c" * 64}], 15, Path(tmp))
            files = sorted(Path(tmp).glob("czesc_*.docx"))
            rows = [r for f in files for r in read_manual(f, en)]
        self.assertEqual(len(files), 2)
        self.assertEqual(rows, [{"hash": "b" * 64, "text": "Story line"}, {"hash": "a" * 64, "text": "Hello\nworld"}])

    def test_export_only_changed_text_and_order(self):
        from scripts.translate import export, read_manual, story_first
        row = lambda c, ns, k, src: {"hash": c * 64, "namespace": ns, "key": k, "source_crc": "1", "source": src}
        en = [row("a", "c_en", "5", "Settings"), row("b", "c_en", "1955100006", "This breeze feels great..."), row("c", "c_scenario_chapter001_en", "2", "Story line"),
              row("d", "c_en", "7", "Quit")]
        self.assertEqual([r["key"] for r in sorted(en, key=story_first)], ["2", "1955100006", "5", "7"])
        done = [{"namespace": r["namespace"], "key": r["key"], "hash": r["hash"]} for r in en]
        en[0] = row("e", "c_en", "5", "Options")
        with tempfile.TemporaryDirectory() as tmp:
            export(en, done, 1000, Path(tmp))
            rows = [r for f in Path(tmp).glob("czesc_*.docx") for r in read_manual(f, en)]
        self.assertEqual(rows, [{"hash": "e" * 64, "text": "Options"}])

    def test_txt_export_import(self):
        from scripts.translate import export, read_manual
        en = [{"hash": c * 64, "namespace": "c_en", "key": k, "source_crc": "1", "source": src} for c, k, src in [("a", "1", "Hello\nworld"), ("b", "2", "Bye")]]
        with tempfile.TemporaryDirectory() as tmp:
            export(en, [], 1000, Path(tmp), txt=True)
            f = Path(tmp) / "czesc_01.txt"
            f.write_text(f.read_text(encoding="utf-8").replace("Hello", "Cześć").replace("world", "świecie").replace("Bye", "Pa"), encoding="utf-8")
            rows = read_manual(f, en)
        self.assertEqual(rows, [{"hash": "a" * 64, "text": "Cześć\nświecie"}, {"hash": "b" * 64, "text": "Pa"}])

    def test_ollama_resumes_after_crash(self):
        from common.data import EN_FIELDS, write_csv
        from common import ollama
        from scripts import translate
        en = [{"hash": f"{i:064x}", "namespace": "c_scenario_chapter001_en", "key": str(i), "source_crc": "1", "source": f"Line number {i}."} for i in range(1, 6)]
        calls = []

        def fake(model, texts, glossary, show, workers, context):
            calls.append(list(texts))
            for t in texts[:2]:
                show(t, "PL " + t)
            if len(calls) == 1:
                raise RuntimeError("awaria")
            return ["PL " + t for t in texts]
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "en.csv", en, EN_FIELDS)
            argv = ["translate", "--en", f"{tmp}/en.csv", "--pl", f"{tmp}/pl.csv", "--out", f"{tmp}/out.csv", "--ollama", "m", "--glossary", f"{tmp}/none.csv", "--context", f"{tmp}/none.txt"]
            with mock.patch.object(ollama, "translate", fake), mock.patch("sys.argv", argv), mock.patch("builtins.print"):
                with self.assertRaises(RuntimeError):
                    translate.main()
                self.assertEqual({r["key"] for r in translate.read_csv(Path(tmp) / "out.csv")}, {"1", "2"})
                translate.main()
            self.assertEqual({r["key"] for r in translate.read_csv(Path(tmp) / "out.csv")}, {"1", "2", "3", "4", "5"})
        self.assertEqual(calls[1], ["Line number 3.", "Line number 4.", "Line number 5."])

    def test_dialogue_only(self):
        from common.data import EN_FIELDS, write_csv
        from common import ollama
        from scripts import translate
        en = [{"hash": f"{i:064x}", "namespace": ns, "key": k, "source_crc": "1", "source": src} for i, (ns, k, src) in enumerate([
            ("c_scenario_chapter001_en", "1", "Hello there, friend."), ("c_en", "5", "Settings"), ("c_en", "1530100001", "Nice to meet you!")], 1)]
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "en.csv", en, EN_FIELDS)
            argv = ["translate", "--en", f"{tmp}/en.csv", "--pl", f"{tmp}/pl.csv", "--ollama", "m", "--dialogue-only", "--glossary", f"{tmp}/x.csv", "--context", f"{tmp}/x.txt"]
            with mock.patch.object(ollama, "translate", lambda m, texts, g, show, w, c: seen.extend(texts) or ["PL " + t for t in texts]), \
                    mock.patch("sys.argv", argv), mock.patch("builtins.print"):
                translate.main()
        self.assertEqual(sorted(seen), ["Hello there, friend.", "Nice to meet you!"])

    def test_redo(self):
        from common.data import EN_FIELDS, PL_FIELDS, write_csv
        from common import ollama
        from scripts import translate
        en = [{"hash": f"{i:064x}", "namespace": "c_en", "key": str(i), "source_crc": "1", "source": src} for i, src in [(1, "Alf is baking."), (2, "Nice day.")]]
        old = [{**r, "text": "stare"} for r in en]
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "en.csv", en, EN_FIELDS)
            write_csv(Path(tmp) / "out.csv", old, PL_FIELDS)
            argv = ["translate", "--en", f"{tmp}/en.csv", "--pl", f"{tmp}/pl.csv", "--out", f"{tmp}/out.csv", "--ollama", "m", "--redo", r"\bAlf\b",
                    "--glossary", f"{tmp}/x.csv", "--context", f"{tmp}/x.txt"]
            with mock.patch.object(ollama, "translate", lambda m, texts, g, show, w, c: seen.extend(texts) or ["nowe " + t for t in texts]), \
                    mock.patch("sys.argv", argv), mock.patch("builtins.print"):
                translate.main()
            rows = {r["key"]: r["text"] for r in translate.read_csv(Path(tmp) / "out.csv")}
        self.assertEqual(seen, ["Alf is baking."])
        self.assertEqual(rows, {"1": "nowe Alf is baking.", "2": "stare"})

    def test_eta(self):
        from scripts.translate import eta
        self.assertIn("minęło 0:01:40, tempo 1.00/s, zostało ok. 0:05:00", eta(1000, 100, 400, now=1100))
        self.assertIn("zostało ok. 0:00:00", eta(1000, 0, 0, now=1000))
        self.assertIn("tempo 2.00/s, zostało ok. 0:02:30", eta(0, 100, 400, now=1000, recent=[(900, 0), (1000, 200)]))

    def test_split_parts(self):
        from scripts.translate import split_parts
        row = lambda i, src, ns="c_en": {"hash": f"{i:064x}", "namespace": ns, "key": str(i), "source_crc": "1", "source": src}
        en = [row(1, "a" * 10), row(2, "b" * 10), row(3, "c" * 10), row(4, "c" * 10, "c_x_en"), row(5, "d" * 10), row(6, "done")]
        parts = split_parts(en, [{"namespace": "c_en", "key": "6", "hash": f"{6:064x}"}], 2)
        self.assertEqual([[r["key"] for r in p] for p in parts], [["1", "2"], ["3", "4", "5"]])
        self.assertEqual(sorted(r["key"] for p in parts for r in p), ["1", "2", "3", "4", "5"])

    def test_translate_saves_before_quota(self):
        from common import deepl
        from common.data import EN_FIELDS, write_csv
        from scripts import translate
        en = [{"hash": f"{i:064x}", "namespace": ns, "key": str(i), "source_crc": "1", "source": f"Line number {i}."}
              for i, ns in [(1, "c_en"), *((i, "c_scenario_chapter001_en") for i in range(2, 2 + deepl.BATCH))]]
        en.append({**en[1], "hash": "f" * 64, "namespace": "c_en", "key": "99"})
        calls = []

        def fake(key, texts, glossary=""):
            calls.append(texts)
            if len(calls) > 1:
                raise deepl.QuotaExceeded()
            return ["PL " + t for t in texts]
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "en.csv", en, EN_FIELDS)
            argv = ["translate", "--en", f"{tmp}/en.csv", "--pl", f"{tmp}/pl.csv"]
            with mock.patch.object(deepl, "translate", fake), mock.patch.dict("os.environ", {"DEEPL_API_KEY": "k:fx"}), \
                    mock.patch("sys.argv", argv), mock.patch("builtins.print"):
                translate.main()
            saved = {r["key"] for r in translate.read_csv(Path(tmp) / "pl.csv")}
        self.assertEqual(calls[0][0], "Line number 2.")
        self.assertEqual(saved, {str(i) for i in range(2, 2 + deepl.BATCH)} | {"99"})
        self.assertEqual(sum(len(c) for c in calls[:1]), deepl.BATCH)

    def test_ollama_packs_and_falls_back(self):
        from common import ollama
        calls = []

        def chat(model, system, text):
            calls.append(text)
            if "[1]" in text and "Bye" in text:
                return "[1] Cześć {Name}\n[3] Pa"
            return {"Hello {Name}": "Cześć {Name}", "Bye": "Pa", "Oops {X}": "zły"}[text]
        shown = []
        with mock.patch.object(ollama, "_chat", chat):
            out = ollama.translate("m", ["Hello {Name}", "Bye", "Oops {X}", "42"], show=lambda a, b: shown.append(a))
        self.assertEqual(out, ["Cześć {Name}", "Pa", None, "42"])
        self.assertEqual(len(shown), 2)
        self.assertEqual(ollama._parse_pack("[1] a\nb\n[2] c", 2), ["a\nb", "c"])

    def test_build_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            build([("c_en", "7", 123, "Witaj")], Path(tmp))
            bundle = json.loads((Path(tmp) / "Spolszczenie.json").read_text(encoding="utf-8"))
        self.assertEqual(bundle, {"tables": {"c_en": {"7": [123, "Witaj"]}}})

    def test_female_variant(self):
        from scripts.build_pak import female_entries
        pl = [{"hash": "a" * 64, "namespace": "c_en", "key": "7", "source_crc": "123", "text": "Zrobiłeś to"},
              {"hash": "b" * 64, "namespace": "c_en", "key": "8", "source_crc": "5", "text": "Pa"}]
        with mock.patch("sys.stderr", io.StringIO()) as err:
            female = female_entries(pl, [{"hash": "a" * 64, "text": "Zrobiłaś to"}, {"hash": "c" * 64, "text": "x"}])
        self.assertIn("c" * 64, err.getvalue())
        with tempfile.TemporaryDirectory() as tmp:
            build([("c_en", "7", 123, "Zrobiłeś to"), ("c_en", "8", 5, "Pa")], Path(tmp), female)
            data = (Path(tmp) / "Spolszczenie.json").read_bytes()
        self.assertEqual(gamepak.load_bundle(data), {"c_en": {"7": [123, "Zrobiłeś to"], "8": [5, "Pa"]}})
        self.assertEqual(gamepak.load_bundle(data, female=True), {"c_en": {"7": [123, "Zrobiłaś to"], "8": [5, "Pa"]}})
        self.assertEqual(json.loads(data)["tables"]["c_en"]["7"], [123, "Zrobiłeś to"])
        with self.assertRaises(ValueError):
            gamepak.load_bundle(b'{"tables": {"c_en": {"5": [1, "x"]}}, "female": {"c_en": {"6": "y"}}}')

    def test_merge_rejects_bad_rows(self):
        with self.assertRaises(ValueError):
            merge([], [{"hash": "zz", "namespace": "", "key": "k", "source_crc": 1, "text": "x"}])


if __name__ == "__main__":
    unittest.main()
