import struct
import unittest

from common import locres
from common.data import from_xml, needs_translation, string_hash, to_xml, tokens
from scripts.build_pak import entries, merge
from scripts.translate import import_manual

ENTRIES = [
    ("", "Hello", 111, "Witaj"),
    ("UI", "Start", 222, "Zażółć gęślą jaźń"),
    ("UI", "Same", 333, "Witaj"),
]


def v3_file(items):
    strings = sorted({t for *_, t in items})
    body = struct.pack("<I", len(items))
    tree = {}
    for ns, key, crc, text in items:
        tree.setdefault(ns, []).append((key, crc, strings.index(text)))
    body += struct.pack("<I", len(tree))
    for ns, keys in tree.items():
        body += struct.pack("<I", 7) + locres.fstring(ns) + struct.pack("<I", len(keys))
        for key, crc, idx in keys:
            body += struct.pack("<I", 9) + locres.fstring(key) + struct.pack("<Ii", crc, idx)
    offset = 16 + 1 + 8 + len(body)
    table = struct.pack("<i", len(strings)) + b"".join(locres.fstring(s) + struct.pack("<i", 1) for s in strings)
    return locres.MAGIC + bytes([3]) + struct.pack("<q", offset) + body + table


class LocresTest(unittest.TestCase):
    def test_roundtrip_compact(self):
        self.assertEqual(sorted(locres.read(locres.write(ENTRIES))), sorted(ENTRIES))

    def test_read_v3(self):
        self.assertEqual(sorted(locres.read(v3_file(ENTRIES))), sorted(ENTRIES))

    def test_corrupt(self):
        with self.assertRaises((ValueError, struct.error)):
            locres.read(locres.write(ENTRIES)[:-5])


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

    def test_merge_rejects_bad_rows(self):
        with self.assertRaises(ValueError):
            merge([], [{"hash": "zz", "namespace": "", "key": "k", "source_crc": 1, "text": "x"}])


if __name__ == "__main__":
    unittest.main()
