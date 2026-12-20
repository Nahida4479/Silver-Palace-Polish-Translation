import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from common import claude_review, google
from common.data import string_hash
from scripts import auto_translate


def fake_google(table):
    def send(payload):
        return "\n".join(table.get(line, "PL " + line) for line in payload.split("\n"))
    return send


class Answer:
    def __init__(self, items, stop="end_turn", tokens=(1000, 500)):
        self.stop_reason = stop
        self.usage = SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1], cache_creation_input_tokens=0)
        self.content = [SimpleNamespace(type="text", text=json.dumps({"items": items}, ensure_ascii=False))]


class FakeClient:
    def __init__(self, fix):
        self.fix = fix
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **request):
        self.calls.append(request)
        items = json.loads(request["messages"][0]["content"])["items"]
        return Answer([{"id": item["id"], "pl": self.fix(item)} for item in items])


class GoogleTest(unittest.TestCase):
    def test_no_real_network(self):
        with mock.patch.object(google, "default_send", side_effect=AssertionError("network")):
            g = google.Google(send=fake_google({}), sleep=lambda _: None)
            self.assertEqual(g.translate(["Hello there"]), ["PL Hello there"])

    def test_mask_keeps_tags_names_and_quotes(self):
        pattern = google.protector(["Red Rose", "Cinderella"])
        text = 'Red Rose said "voyaging" to {Player}.\\nCinderella <b>smiled</b>.'
        masked, kept = google.mask(text, pattern)
        self.assertNotIn("Red Rose", masked)
        self.assertNotIn("voyaging", masked)
        self.assertEqual(google.unmask(masked, kept), text)
        self.assertIsNone(google.unmask(masked.replace("[[0]]", ""), kept))
        self.assertEqual(google.unmask(masked.replace("[[1]]", "[[ 1 ]]"), kept), text)

    def test_packs_requests_and_falls_back_to_single(self):
        sent = []

        def send(payload):
            sent.append(payload)
            lines = payload.split("\n")
            return "\n".join("PL " + line for line in lines) if len(lines) == 1 else "zlepione"

        g = google.Google(send=send, sleep=lambda _: None)
        out = g.translate(["Hello there", "Good night", "{0}"])
        self.assertEqual(out, ["PL Hello there", "PL Good night", "{0}"])
        self.assertEqual(sent[0], "Hello there\nGood night")
        self.assertEqual(len(sent), 3)

    def test_backoff_then_blocked_keeps_progress(self):
        waits, state = [], {"n": 0}

        def send(payload):
            state["n"] += 1
            if state["n"] == 1:
                return "PL " + payload
            raise RuntimeError("429")

        g = google.Google(send=send, sleep=waits.append, delay=0.5, retries=3, backoff=5)
        with mock.patch.object(google, "PACK_TEXTS", 1), mock.patch("builtins.print"):
            out = g.translate(["One line here", "Two lines here", "Three lines"])
        self.assertTrue(g.blocked)
        self.assertEqual(out, ["PL One line here", None, None])
        self.assertIn(5, waits)
        self.assertIn(10, waits)

    def test_char_limit_leaves_rest_for_later(self):
        g = google.Google(send=fake_google({}), sleep=lambda _: None)
        self.assertEqual(g.translate(["abc def", "ghi jkl"], max_chars=8), ["PL abc def", None])


class ReviewTest(unittest.TestCase):
    def test_budget_stops_calls(self):
        client = FakeClient(lambda item: item["draft"] or "x")
        budget = claude_review.Budget(run_limit=0.05, month_limit=5, month_spent=0)
        reviewer = claude_review.Reviewer("k", budget, client=client)
        items = [{"id": i, "en": "word " * 200, "draft": "słowo " * 200} for i in range(10)]
        with mock.patch("builtins.print"):
            results = reviewer.review(items)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(results), 1)
        self.assertLessEqual(budget.spent, 0.05)
        request = client.calls[0]
        self.assertEqual(request["model"], "claude-sonnet-5-5")
        self.assertEqual(request["max_tokens"], claude_review.MAX_TOKENS)
        self.assertEqual(request["output_config"]["effort"], "medium")

    def test_month_limit(self):
        budget = claude_review.Budget(run_limit=1, month_limit=5, month_spent=4.99)
        self.assertFalse(budget.allows(0.05))
        self.assertTrue(budget.allows(0.005))

    def test_skips_truncated_answer(self):
        client = FakeClient(lambda item: "x")
        client.create = lambda **r: Answer([{"id": 0, "pl": "x"}], stop="max_tokens")
        client.beta.messages.create = client.create
        reviewer = claude_review.Reviewer("k", claude_review.Budget(1, 5, 0), client=client)
        with mock.patch("builtins.print"):
            self.assertEqual(reviewer.review([{"id": 0, "en": "Hi there", "draft": "Cześć"}]), {})


class AutoTranslateTest(unittest.TestCase):
    def row(self, key, source):
        return {"hash": string_hash("c_scenario_test_en", key, 7, source), "namespace": "c_scenario_test_en", "key": key, "source_crc": 7, "source": source}

    def test_flow(self):
        rows = [
            self.row("1", "Cinderella opens the door."),
            self.row("2", "Cinderella opens the door."),
            self.row("3", "The camphor smells odd."),
            self.row("4", "Broken {Tag} text"),
            self.row("5", "Known line"),
        ]
        table = {"[[0]] opens the door.": "[[0]] otwiera drzwi.", "The camphor smells odd.": "Kamfora dziwnie pachnie.", "Broken [[0]] text": "Zepsuty tekst"}

        def fix(item):
            if item["en"].startswith("The camphor"):
                return "Kamfora (substancja o zapachu maści rozgrzewających) dziwnie pachnie."
            if item["en"].startswith("Cinderella"):
                return "Kopciuszek otwiera drzwi."
            return item["draft"]

        client = FakeClient(fix)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "ready.json").write_text(json.dumps({"strings": rows + [{"hash": "zz"}, {**self.row("6", "Open Settings"), "namespace": "c_en"}]}), encoding="utf-8")
            (tmp / "pending.json").write_text(json.dumps({"strings": []}), encoding="utf-8")
            (tmp / "pl.csv").write_text(f"hash,namespace,key,source_crc,text\n{rows[4]['hash']},c_en,5,7,Znana linia\n", encoding="utf-8")
            (tmp / "names.txt").write_text("Cinderella\n", encoding="utf-8")
            argv = ["x", "--ready", str(tmp / "ready.json"), "--pending", str(tmp / "pending.json"), "--pl", str(tmp / "pl.csv"),
                    "--names", str(tmp / "names.txt"), "--context", str(tmp / "none.txt"), "--glossary", str(tmp / "none.csv"),
                    "--usage", str(tmp / "usage.json")]
            with mock.patch("sys.argv", argv), mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k", "GOOGLE_DELAY": "0"}), \
                    mock.patch.object(google, "default_send", lambda: fake_google(table)), \
                    mock.patch.object(auto_translate, "Reviewer", lambda *a: claude_review.Reviewer(*a, client=client)), \
                    mock.patch("builtins.print"):
                auto_translate.main()
            pending = json.loads((tmp / "pending.json").read_text(encoding="utf-8"))
            usage = json.loads((tmp / "usage.json").read_text(encoding="utf-8"))
        texts = {row["key"]: row["text"] for row in pending["strings"]}
        self.assertEqual(texts["1"], "Cinderella otwiera drzwi.")
        self.assertEqual(texts["2"], "Cinderella otwiera drzwi.")
        self.assertEqual(texts["3"], "Kamfora (substancja o zapachu maści rozgrzewających) dziwnie pachnie.")
        self.assertEqual(texts["5"], "Znana linia")
        self.assertNotIn("4", texts)
        self.assertNotIn("6", texts)
        self.assertEqual(pending["review"], [rows[3]["hash"]])
        self.assertGreater(sum(usage.values()), 0)
        self.assertEqual(len(client.calls), 1)


if __name__ == "__main__":
    unittest.main()
