import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from app import updater as u


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root / "Spolszczenie.exe"
        self.target.write_bytes(b"old")
        self.original = self.target.stat()
        self.backup = self.root / "Spolszczenie.exe.sp-previous"

    def stage(self):
        staged = self.root / "stage" / u.ASSET
        staged.parent.mkdir()
        staged.write_bytes(b"new")
        return staged

    def test_numeric_stable_only(self):
        def release(tag, **extra):
            return dict(tag_name=tag, assets=[{"name": u.ASSET}, {"name": "SHA256SUMS"}], **extra)
        releases = [release("v500"), release("app-v2.0.0", draft=True),
                    release("app-v4.0.0", prerelease=True), release("app-v1.0.10"),
                    release("app-v1.0.9"), release("app-v3.0.0-beta"), {"tag_name": "app-v5.0.0"}]
        with patch.object(u.core, "fetch", return_value=json.dumps(releases)):
            self.assertEqual(u.latest("app-v1.0.8"), "app-v1.0.10")
            self.assertIsNone(u.latest("app-v1.0.10"))
            self.assertIsNone(u.latest("app-v1.0.11"))
            self.assertIsNone(u.latest(""))

    def test_checksum_is_specific_to_asset(self):
        row = "a"*64 + "  " + u.ASSET + "\n"
        with patch.object(u.core, "fetch", return_value=row.encode()) as fetch:
            self.assertEqual(u.checksum("app-v2.0.0"), "a"*64)
            for bad in (row*2, row.replace(u.ASSET, "other"), row[1:]):
                fetch.return_value = bad.encode()
                with self.assertRaises(ValueError):
                    u.checksum("app-v2.0.0")

    def test_bad_download_never_starts(self):
        with patch.object(u.sys, "executable", str(self.target)), \
                patch.object(u, "latest", return_value="app-v2.0.0"), \
                patch.object(u, "checksum", return_value="0"*64), \
                patch.object(u.core.urllib.request, "urlopen") as request, \
                patch.object(u.subprocess, "run") as run:
            request.return_value.__enter__.return_value.read.side_effect = [b"invalid", b""]
            ready = Mock()
            u.prepare("app-v1.0.0", Mock(), ready)
            run.assert_not_called()
            ready.assert_not_called()
            self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_wait_for_game_and_failed_probe(self):
        with patch.object(u.sys, "executable", str(self.target)), \
                patch.object(u, "latest", return_value="app-v2.0.0"), \
                patch.object(u, "checksum", return_value=hashlib.sha256(b"new").hexdigest()), \
                patch.object(u.core, "download", side_effect=lambda url, p, digest: p.write_bytes(b"new")), \
                patch.object(u, "game_running", side_effect=[True, True, False]), \
                patch.object(u.time, "sleep") as sleep, \
                patch.object(u.subprocess, "run", side_effect=subprocess.TimeoutExpired("probe", 90)):
            ready = Mock()
            u.prepare("app-v1.0.0", Mock(), ready)
            sleep.assert_called_once()
            ready.assert_not_called()
            self.assertEqual(self.target.read_bytes(), b"old")

    @patch.object(u, "game_running", return_value=True)
    def test_game_reopened(self, running):
        self.assertFalse(u.install(self.target, self.stage(), self.original, True))
        self.assertEqual(self.target.read_bytes(), b"old")

    @patch.object(u, "game_running", return_value=False)
    def test_restore_when_launch_fails(self, running):
        for windows in (True, False):
            with self.subTest(windows=windows), patch.object(u.core, "IS_WIN", windows), \
                    patch.object(u.subprocess, "Popen", side_effect=OSError), \
                    patch.object(u.os, "execve", side_effect=OSError):
                with self.assertRaises(OSError):
                    u.install(self.target, self.stage(), self.original, True)
                self.assertEqual(self.target.read_bytes(), b"old")

    @patch.object(u, "game_running", return_value=False)
    def test_install_keeps_settings_and_backup(self, running):
        state = self.root / "state.json"
        state.write_bytes(b'{"player":"female","bubble_colors":["#eeeeee"]}')
        with patch.object(u.core, "IS_WIN", True), patch.object(u.subprocess, "Popen") as start:
            self.assertTrue(u.install(self.target, self.stage(), self.original, False))
            self.assertIn("--no-auto-subtitles", start.call_args.args[0])
            self.assertEqual(start.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(self.target.read_bytes(), b"new")
        self.assertEqual(self.backup.read_bytes(), b"old")
        self.assertEqual(json.loads(state.read_bytes())["player"], "female")
