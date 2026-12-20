import os
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ.update(
    DB_PATH=os.path.join(TMP, "test.db"),
    ACTIONS_SECRET="s" * 40,
    IP_SALT="p" * 40,
    MIN_REPORTERS="2",
    WORKER_INTERVAL="3600",
    RATE_LIMIT_PER_MIN="1000",
    TRUST_CF_HEADER="1",
    SUBMIT_COOLDOWN="0",
)

from fastapi.testclient import TestClient

from common import config
from common.data import string_hash
from server import app as server
from server import db

AUTH = {"Authorization": "Bearer " + "s" * 40}


def line(key, source="Hello world"):
    return {"hash": string_hash("c_scenario_test_en", key, 5, source), "namespace": "c_scenario_test_en", "key": key, "source_crc": 5, "source": source}


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(server.app).__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def submit(self, ip, *lines):
        return self.client.post("/v1/submit", json={"game_build": "b1", "strings": list(lines)}, headers={"CF-Connecting-IP": ip})

    def test_flow(self):
        item = line("Flow")
        self.assertEqual(self.submit("1.1.1.1", item).json(), {"accepted": 1, "known": 0, "queued": 1})
        self.submit("1.1.1.1", item)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT status FROM strings WHERE hash=?", (item["hash"],)).fetchone()[0], "queued")
        self.submit("2.2.2.2", item)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT status FROM strings WHERE hash=?", (item["hash"],)).fetchone()[0], "ready")
            con.execute("UPDATE strings SET status='translated', text='Witaj świecie' WHERE hash=?", (item["hash"],))
        self.assertEqual(self.client.post("/v1/status", json={"hashes": [item["hash"]]}).json()[item["hash"]], "pending")

        self.assertEqual(self.client.get("/v1/pending").status_code, 401)
        pending = self.client.get("/v1/pending", headers=AUTH).json()["strings"]
        self.assertIn("Witaj świecie", [p["text"] for p in pending])
        self.assertEqual(pending[0]["source"], item["source"])

        url = f"{config.RELEASE_PREFIX}v7/{config.PAK_NAME}"
        bad = {"hashes": [item["hash"]], "version": 7, "sha256": "a" * 64, "url": "https://evil.example/x.pak"}
        self.assertEqual(self.client.post("/v1/ack", json=bad, headers=AUTH).status_code, 400)
        good = {**bad, "url": url}
        self.assertEqual(self.client.post("/v1/ack", json=good, headers=AUTH).status_code, 200)
        self.assertEqual(self.client.get("/v1/manifest").json()["url"], url)
        self.assertEqual(self.client.post("/v1/status", json={"hashes": [item["hash"]]}).json()[item["hash"]], "translated")
        old = {**good, "version": 3, "url": f"{config.RELEASE_PREFIX}v3/{config.PAK_NAME}"}
        self.assertEqual(self.client.post("/v1/ack", json=old, headers=AUTH).status_code, 409)

    def test_ready_for_actions(self):
        done, bad = line("ReadyA", "Hello there"), line("ReadyB", "Broken {x}")
        for item in (done, bad):
            self.submit("5.5.5.5", item)
            self.submit("6.6.6.6", item)
        self.assertEqual(self.client.get("/v1/ready").status_code, 401)
        ready = {r["hash"]: r for r in self.client.get("/v1/ready", headers=AUTH).json()["strings"]}
        self.assertEqual(ready[done["hash"]]["source"], "Hello there")
        body = {"hashes": [done["hash"]], "review": [bad["hash"]], "version": 50, "sha256": "a" * 64, "url": f"{config.RELEASE_PREFIX}v50/{config.PAK_NAME}"}
        self.assertEqual(self.client.post("/v1/ack", json=body, headers=AUTH).status_code, 200)
        with db.connect() as con:
            states = dict(con.execute("SELECT hash, status FROM strings WHERE hash IN (?, ?)", (done["hash"], bad["hash"])).fetchall())
        self.assertEqual(states, {done["hash"]: "released", bad["hash"]: "review"})
        self.assertNotIn(done["hash"], [r["hash"] for r in self.client.get("/v1/ready", headers=AUTH).json()["strings"]])

    def test_full_queue_reports_retry(self):
        from unittest.mock import patch
        item = line("Full")
        with patch.object(server, "MAX_QUEUED", 0):
            reply = self.submit("7.8.9.1", item).json()
        self.assertEqual(reply["accepted"], 0)
        self.assertEqual(reply["retry"], [item["hash"]])
        self.assertEqual(self.submit("7.8.9.1", item).json()["accepted"], 1)

    def test_rejects_wrong_hash(self):
        item = {**line("Bad"), "hash": "0" * 64}
        self.assertEqual(self.submit("3.3.3.3", item).status_code, 400)

    def test_limits(self):
        too_long = line("Long", "x" * (config.MAX_SOURCE_CHARS + 1))
        self.assertEqual(self.submit("4.4.4.4", too_long).status_code, 422)
        big = "x" * (server.MAX_BODY + 1)
        self.assertEqual(self.client.post("/v1/status", content=big, headers={"Content-Type": "application/json"}).status_code, 413)

    def test_submit_cooldown(self):
        old = server.SUBMIT_COOLDOWN
        server.SUBMIT_COOLDOWN = 30
        try:
            self.assertEqual(self.submit("8.8.8.8", line("Cool")).status_code, 200)
            self.assertEqual(self.submit("8.8.8.8", line("Cool")).status_code, 429)
            self.assertEqual(self.submit("8.8.4.4", line("Cool")).status_code, 200)
        finally:
            server.SUBMIT_COOLDOWN = old

    def test_rate_limit(self):
        old = server.RATE_LIMIT
        server.RATE_LIMIT = 2
        try:
            codes = [self.client.get("/v1/manifest", headers={"CF-Connecting-IP": "9.9.9.9"}).status_code for _ in range(3)]
            self.assertEqual(codes[-1], 429)
        finally:
            server.RATE_LIMIT = old


if __name__ == "__main__":
    unittest.main()
