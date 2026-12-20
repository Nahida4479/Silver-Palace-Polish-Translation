import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()

import hashlib
import json

from app import core
from common import config, gamepak

GITHUB_MANIFEST = core.github_manifest


class AppTest(unittest.TestCase):
    def setUp(self):
        for patcher in (mock.patch.object(config, "SERVER_URL", "https://serwer.test"), mock.patch.object(core, "github_manifest", return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_local_mode_skips_server(self):
        messages = []
        with mock.patch.object(config, "SERVER_URL", ""), mock.patch.object(core, "api") as api:
            self.assertFalse(core.sync(messages.append))
            self.assertFalse(core.poll(messages.append))
            core.submit_missing(Path("."), messages.append)
        api.assert_not_called()
        self.assertIn("Tryb lokalny", messages[-1])

    def test_github_release_manifest(self):
        releases = [
            {"tag_name": "app-v9", "assets": [{"name": "Spolszczenie.exe"}]},
            {"tag_name": "v12", "draft": True, "assets": [{"name": config.PAK_NAME}, {"name": config.PAK_NAME + ".sha256"}]},
            {"tag_name": "v11", "assets": [{"name": config.PAK_NAME}, {"name": config.PAK_NAME + ".sha256"}]},
            {"tag_name": "v10", "assets": [{"name": config.PAK_NAME}, {"name": config.PAK_NAME + ".sha256"}]},
        ]
        calls = []

        def fetch(url, limit):
            calls.append(url)
            return json.dumps(releases).encode() if url == core.RELEASES_URL else ("b" * 64 + "  x\n").encode()

        with mock.patch.object(core, "fetch", fetch):
            manifest = GITHUB_MANIFEST({})
            self.assertEqual(manifest, {"version": 11, "sha256": "b" * 64, "url": f"{config.RELEASE_PREFIX}v11/{config.PAK_NAME}"})
            self.assertTrue(core.valid_manifest(manifest))
            calls.clear()
            GITHUB_MANIFEST({"version": 11, "sha256": "c" * 64})
            self.assertEqual(calls, [core.RELEASES_URL])
        with mock.patch.object(core, "github_manifest", side_effect=OSError), mock.patch.object(core, "api", return_value={"x": 1}) as api:
            self.assertEqual(core.latest_manifest({}), {"x": 1})
            api.assert_called_once()

    def test_player_choice_is_remembered(self):
        self.assertFalse(core.female_player())
        core.set_female_player(True)
        self.assertTrue(core.female_player())
        self.assertEqual(core.load_state()["player"], "female")
        core.set_female_player(False)
        self.assertFalse(core.female_player())

    def test_manifest_validation(self):
        good = {"version": 3, "sha256": "a" * 64, "url": f"{config.RELEASE_PREFIX}v3/{config.PAK_NAME}"}
        self.assertTrue(core.valid_manifest(good))
        self.assertFalse(core.valid_manifest({**good, "url": "https://evil.example/Spolszczenie_P.pak"}))
        self.assertFalse(core.valid_manifest({**good, "sha256": "zz"}))

    def test_sync_and_subtitle_pairs(self):
        story = "c_scenario_chapter001_en"
        tables = {story: {"1": [gamepak.source_crc("Hello"), "Cześć"], "2": [gamepak.source_crc("Old bye"), "Pa"]},
                  "c_en": {"5": [gamepak.source_crc("Menu"), "Menu PL"], "1955100006": [gamepak.source_crc("This breeze feels great..."), "Ten wiatr jest cudowny..."],
                           "1010000007": [gamepak.source_crc("Please select your reward first."), "Najpierw wybierz nagrodę."]}}
        ocr = {story + ":1": [gamepak.source_crc("Hello"), "hello"],
               "c_en:1955100006": [gamepak.source_crc("This breeze feels great..."), "this breeze feels great"]}
        payload = json.dumps({"tables": tables, "ocr": ocr}).encode()
        manifest = {"version": 1, "sha256": hashlib.sha256(payload).hexdigest(), "url": f"{config.RELEASE_PREFIX}v1/{config.PAK_NAME}"}
        with mock.patch.object(core, "api", return_value=manifest), \
                mock.patch.object(core, "download", lambda url, dest, expected: dest.write_bytes(payload)):
            self.assertTrue(core.sync(lambda _: None))
            self.assertFalse(core.sync(lambda _: None))
        english = {(story, 1): "Hello", (story, 2): "Bye", (story, 3): "New", ("c_en", 5): "Menu", ("c_en", 1955100006): "This breeze feels great...",
                   ("c_en", 1010000007): "Please select your reward first.", ("c_en", 6): "Settings"}
        with mock.patch.object(gamepak, "english_texts", return_value=english), mock.patch.object(core, "game_keys", return_value=[]):
            with mock.patch.object(gamepak, "english_texts", side_effect=OSError("PAK")):
                self.assertEqual(core.subtitle_pairs(), [("hello", "Cześć"), ("this breeze feels great", "Ten wiatr jest cudowny...")])
            build, missing = core.find_missing(Path("."))
        self.assertEqual(sorted(m["key"] for m in missing), ["2", "3"])

    def test_sync_rejects_bad_bundle(self):
        payload = b'{"tables": {"../x": {}}}'
        manifest = {"version": 2, "sha256": hashlib.sha256(payload).hexdigest(), "url": f"{config.RELEASE_PREFIX}v2/{config.PAK_NAME}"}
        core.bundle_path().unlink(missing_ok=True)
        with mock.patch.object(core, "api", return_value=manifest), \
                mock.patch.object(core, "download", lambda url, dest, expected: dest.write_bytes(payload)):
            with self.assertRaises(ValueError):
                core.sync(lambda _: None)
        self.assertFalse(core.bundle_path().exists())
        self.assertFalse(core.bundle_path().with_name(config.PAK_NAME + ".new").exists())

    def test_submit_cooldown(self):
        messages = []
        missing = [{"hash": str(i).zfill(64), "namespace": "", "key": str(i), "source_crc": 0, "source": "x"} for i in range(config.MAX_BATCH + 5)]
        with mock.patch.object(core, "find_missing", return_value=("b", missing)), mock.patch.object(core, "api") as api:
            api.return_value = {"accepted": config.MAX_BATCH}
            core.submit_missing(Path("."), messages.append)
            core.submit_missing(Path("."), messages.append)
            self.assertEqual(api.call_count, 1)
            self.assertEqual(core.load_state()["unsent"], 5)
            self.assertIn("Odczekaj", messages[-1])
            state = core.load_state()
            state["last_submit"] -= 31
            core.save_state(state)
            api.return_value = {"accepted": 5}
            core.submit_missing(Path("."), messages.append)
            self.assertEqual(api.call_count, 2)
            self.assertEqual(core.load_state()["unsent"], 0)

    def test_take_batch_respects_size(self):
        small = [{"source": "x"}] * (config.MAX_BATCH + 10)
        self.assertEqual(len(core.take_batch(small)), config.MAX_BATCH)
        big = [{"source": "x" * (config.MAX_BODY // 5)}] * 5
        self.assertEqual(len(core.take_batch(big)), 2)

    def test_server_url_requires_https(self):
        with mock.patch.object(config, "SERVER_URL", "http://evil.example"):
            with self.assertRaises(ValueError):
                core.server_url()

    def test_steam_and_proton(self):
        with tempfile.TemporaryDirectory() as tmp:
            steam = Path(tmp)
            apps = steam / "steamapps"
            game = apps / "common" / "SilverPalace"
            proton = apps / "compatdata" / "123" / "pfx" / "drive_c" / "Program Files" / "Silver Palace"
            for folder in (game, proton):
                (folder / "Game" / "Content" / "Paks").mkdir(parents=True)
                (folder / "Game" / "Content" / "Paks" / "a.pak").write_bytes(b"")
            (apps / "appmanifest_42.acf").write_text('"AppState" { "appid" "42" "name" "Silver Palace" "installdir" "SilverPalace" }')
            found = list(core.steam_candidates([steam]))
            self.assertIn((game, "steam_42"), found)
            self.assertIn((proton, ""), found)

    def test_friendly_errors(self):
        import urllib.error
        from app.main import friendly
        self.assertNotIn("Errno", friendly(urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))))
        self.assertIn("nie ma jeszcze", friendly(urllib.error.HTTPError("u", 404, "x", {}, None)))
        self.assertEqual(friendly(ValueError("Suma się nie zgadza")), "Suma się nie zgadza")

    def test_paks_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            paks = Path(tmp) / "SilverPalace" / "Content" / "Paks"
            paks.mkdir(parents=True)
            self.assertIsNone(core.paks_dir(tmp))
            (paks / "pakchunk0-Windows.pak").write_bytes(b"")
            self.assertEqual(core.paks_dir(tmp), paks)
            launcher = Path(tmp) / "SilverPalaceLauncherGlobal"
            deep = launcher / "Silver Palace" / "SilverPalace" / "Content" / "Paks"
            deep.mkdir(parents=True)
            (deep / "a.pak").write_bytes(b"")
            (deep / "version.txt").write_text("Version: 1.0.1.0")
            self.assertEqual(core.paks_dir(launcher), deep)
            self.assertEqual(core.game_build(deep), "1.0.1.0")
            (launcher / "Silver Palace" / "SilverPalace" / "Saved" / "PersistentDownloadDir" / "Paks" / "Text-1.0.1.14-001").mkdir(parents=True)
            (launcher / "Silver Palace" / "SilverPalace" / "Saved" / "PersistentDownloadDir" / "Paks" / "Text-1.0.1.14-001" / "a.pak").write_bytes(b"")
            self.assertEqual(core.game_build(deep), "1.0.1.14")


if __name__ == "__main__":
    unittest.main()
