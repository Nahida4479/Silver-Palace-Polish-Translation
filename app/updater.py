"""Background release check and handoff for one-file GUI installations."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from app import core, game_process
from common import config

ASSET = "Spolszczenie-windows.exe" if core.IS_WIN else "Spolszczenie-linux"
TAG = re.compile(r"app-v(\d{1,9})\.(\d{1,9})\.(\d{1,9})")


def version(tag):
    match = TAG.fullmatch(tag)
    return tuple(map(int, match.groups())) if match else ()


def current():
    if not getattr(sys, "frozen", False):
        return ""
    try:
        return (Path(sys._MEIPASS) / "app-version.txt").read_text(encoding="ascii").strip()
    except OSError:
        return ""


def latest(installed):
    best, tag = version(installed), None
    if not best:
        return None
    # Translation releases can occupy an entire page.
    for page in range(1, 6):
        url = f"https://api.github.com/repos/{config.REPO}/releases?per_page=100&page={page}"
        releases = json.loads(core.fetch(url, 16 << 20))
        for release in releases:
            candidate = release.get("tag_name", "")
            if release.get("draft") or release.get("prerelease") or version(candidate) <= best:
                continue
            if {ASSET, "SHA256SUMS"} <= {a["name"] for a in release.get("assets", [])}:
                best, tag = version(candidate), candidate
        if tag or len(releases) < 100:
            break
    return tag


def checksum(tag):
    data = core.fetch(f"{config.RELEASE_PREFIX}{tag}/SHA256SUMS", 16384).decode("ascii")
    matches = re.findall(rf"^([a-fA-F0-9]{{64}}) [ *]{re.escape(ASSET)}\r?$", data, re.M)
    if len(matches) != 1:
        raise ValueError("Brak jednoznacznej sumy SHA-256 aplikacji")
    return matches[0].lower()


def game_running():
    root = core.load_state().get("game_dir")
    paks = core.paks_dir(root) if root else None
    folder = paks.parent.parent if paks else root
    if core.IS_WIN:
        import ctypes as c
        capacity = 1024
        while True:
            ids = (c.c_ulong * capacity)()
            used = c.c_ulong()
            if not c.windll.psapi.EnumProcesses(ids, c.sizeof(ids), c.byref(used)):
                raise c.WinError()
            if used.value < c.sizeof(ids):
                pids = ids[:used.value // c.sizeof(c.c_ulong)]
                break
            capacity *= 2
    else:
        pids = (int(name) for name in os.listdir("/proc") if name.isdecimal())
    return any(game_process.owns_game(pid, folder) for pid in pids)


def environment():
    # A new one-file bootloader must extract its own libraries.
    return dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")


def prepare(installed, log, ready):
    target = Path(sys.executable)
    try:
        original = target.stat()
        tag = latest(installed)
        if not tag:
            return
        log(f"Pobieram aktualizację aplikacji {tag} w tle.")
        expected = checksum(tag)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".sp-update-") as directory:
            staged = Path(directory) / ASSET
            core.download(f"{config.RELEASE_PREFIX}{tag}/{ASSET}", staged, expected)
            staged.chmod(original.st_mode & 0o755)
            if game_running():
                log("Aktualizacja pobrana. Zaczekam na zamknięcie gry.")
                while game_running():
                    time.sleep(10)
            subprocess.run([str(staged), "--probe-update", tag], env=environment(),
                           check=True, timeout=90)
            if core.sha256_file(staged) != expected:
                raise ValueError("Plik zmienił się po pobraniu")
            ready(target, staged, original)
    except Exception as error:
        log(f"Nie zainstalowano aktualizacji aplikacji ({type(error).__name__}). Poprzednia wersja pozostaje aktywna.")


def install(target, staged, original, enabled):
    if not os.path.samestat(original, target.stat()) or game_running():
        return False
    backup = target.with_name(target.name + ".sp-previous")
    args = [str(target), "--auto-subtitles" if enabled else "--no-auto-subtitles"]
    env = environment()
    if core.IS_WIN:
        # Windows allows renaming a running image but may deny overwriting it.
        os.replace(target, backup)
    else:
        link = staged.parent / "previous"
        os.link(target, link)
        os.replace(link, backup)
    try:
        os.replace(staged, target)
        staged.parent.rmdir()
        if core.IS_WIN:
            subprocess.Popen(args, env=env)
        else:
            # Keep the existing systemd service and its main process alive.
            os.execve(target, args, env)
    except BaseException:
        os.replace(backup, target)
        raise
    return True
