import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import certifi

from common import config, locres
from common.data import HEX64, string_hash

IS_WIN = sys.platform == "win32"
SSL = ssl.create_default_context(cafile=certifi.where())
HEADERS = {"User-Agent": "spolszczenie-silver-palace", "Content-Type": "application/json"}
APP_NAME = re.compile(r"[A-Za-z0-9_-]{1,128}")
SYNC_EVERY = 15 * 60
SUBMIT_COOLDOWN = 30


def state_file():
    base = os.environ.get("APPDATA") if IS_WIN else os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    folder = Path(base) / "spolszczenie-silver-palace"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "state.json"


def load_state():
    try:
        data = json.loads(state_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state):
    path = state_file()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def server_url():
    url = config.SERVER_URL
    if not (url.startswith("https://") or re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?$", url)):
        raise ValueError("Adres serwera musi używać HTTPS")
    return url


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(server_url() + path, data=data, headers=HEADERS, method=method)
    with urllib.request.urlopen(request, timeout=30, context=SSL) as response:
        return json.loads(response.read(8 * 1024 * 1024))


def norm(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def matches(text):
    return any(title in norm(text) for title in config.GAME_TITLES)


def paks_dir(root):
    root = Path(root)
    for base in [root, *root.glob("*"), *root.glob("*/*")]:
        folder = base / "Content" / "Paks"
        if folder.is_dir() and any(folder.glob("*.pak")):
            return folder
    return None


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def steam_candidates(roots):
    for root in roots:
        text = read_text(root / "steamapps" / "libraryfolders.vdf")
        for library in [root, *map(Path, re.findall(r'"path"\s+"([^"]+)"', text))]:
            apps = Path(str(library).replace("\\\\", "\\")) / "steamapps"
            if not apps.is_dir():
                continue
            for manifest in apps.glob("appmanifest_*.acf"):
                acf = read_text(manifest)
                name = re.search(r'"name"\s+"([^"]*)"', acf)
                folder = re.search(r'"installdir"\s+"([^"]*)"', acf)
                appid = re.search(r'"appid"\s+"(\d+)"', acf)
                if name and folder and appid and matches(name.group(1) + folder.group(1)):
                    yield apps / "common" / folder.group(1), f"steam_{appid.group(1)}"
            for game in apps.glob("common/*"):
                if matches(game.name):
                    yield game, ""
            for game in [*apps.glob("compatdata/*/pfx/drive_c/Program Files*/*"), *apps.glob("compatdata/*/pfx/drive_c/Program Files*/Epic Games/*")]:
                if matches(game.name):
                    yield game, ""


def windows_candidates():
    manifests = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    for item in manifests.glob("*.item") if manifests.is_dir() else []:
        data = read_json(item) or {}
        if matches(data.get("DisplayName", "")):
            yield Path(data.get("InstallLocation", "")), data.get("AppName", "")
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        base = Path(os.environ.get(env, r"C:\Program Files"))
        for folder in [*base.glob("*"), *base.glob("Epic Games/*")]:
            if matches(folder.name):
                yield folder, ""
    yield from steam_candidates([Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam"])


def linux_candidates():
    home = Path.home()
    for cfg in [
        home / ".config/heroic/legendaryConfig/legendary/installed.json",
        home / ".var/app/com.heroicgameslauncher.hgl/config/heroic/legendaryConfig/legendary/installed.json",
    ]:
        data = read_json(cfg)
        for app_name, info in (data.items() if isinstance(data, dict) else []):
            if isinstance(info, dict) and matches(info.get("title", "")):
                yield Path(info.get("install_path", "")), app_name
    for folder in [home / ".config/lutris/games", home / ".local/share/lutris/games"]:
        for yml in folder.glob("*.yml") if folder.is_dir() else []:
            for exe in re.findall(r"^\s*exe:\s*['\"]?(.+?)['\"]?\s*$", read_text(yml), re.M):
                if matches(exe):
                    for parent in list(Path(exe).parents)[:4]:
                        yield parent, ""
    for base in [home / ".local/share/bottles/bottles", home / ".var/app/com.usebottles.bottles/data/bottles/bottles"]:
        for folder in [*base.glob("*/drive_c/Program Files*/*"), *base.glob("*/drive_c/Program Files*/Epic Games/*")]:
            if matches(folder.name):
                yield folder, ""
    for folder in [*home.glob("Games/*"), *home.glob("Games/Heroic/*")]:
        if matches(folder.name):
            yield folder, ""
    yield from steam_candidates([home / ".steam/steam", home / ".local/share/Steam", home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"])


def find_game():
    for root, app_name in windows_candidates() if IS_WIN else linux_candidates():
        try:
            if str(root) and paks_dir(root):
                return str(root), app_name if APP_NAME.fullmatch(app_name or "") else ""
        except OSError:
            continue
    return None, ""


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url, dest, expected):
    digest, size = hashlib.sha256(), 0
    request = urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]})
    try:
        with urllib.request.urlopen(request, timeout=60, context=SSL) as response, open(dest, "wb") as f:
            while chunk := response.read(1 << 20):
                size += len(chunk)
                if size > config.MAX_PAK_BYTES:
                    raise ValueError("Pobierany plik jest za duży")
                digest.update(chunk)
                f.write(chunk)
        if digest.hexdigest() != expected:
            raise ValueError("Suma SHA256 pobranego pliku się nie zgadza")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def valid_manifest(m):
    return (
        isinstance(m, dict)
        and isinstance(m.get("version"), int)
        and isinstance(m.get("sha256"), str) and HEX64.fullmatch(m["sha256"])
        and m.get("url") == f"{config.RELEASE_PREFIX}v{m['version']}/{config.PAK_NAME}"
    )


def try_replace(src, dst):
    try:
        os.replace(src, dst)
        return True
    except PermissionError:
        return False


def target_pak(paks):
    mods = Path(paks) / "~mods"
    mods.mkdir(exist_ok=True)
    return mods / config.PAK_NAME


def sync(paks, log):
    target = target_pak(paks)
    staged = target.with_name(target.name + ".new")
    state = load_state()
    manifest = api("GET", "/v1/manifest")
    if not valid_manifest(manifest):
        raise ValueError("Serwer zwrócił niepoprawny manifest")
    expected, version = manifest["sha256"], manifest["version"]
    state["last_check"] = time.time()
    if target.exists() and sha256_file(target) == expected:
        staged.unlink(missing_ok=True)
        state.update(version=version, sha256=expected)
        save_state(state)
        log(f"Tłumaczenie aktualne (wersja {version}).")
        return False
    if not (staged.exists() and sha256_file(staged) == expected):
        log(f"Pobieram wersję {version}...")
        download(manifest["url"], staged, expected)
    if try_replace(staged, target):
        state.update(version=version, sha256=expected)
        log(f"Zainstalowano tłumaczenie w wersji {version}.")
    else:
        log("Gra jest uruchomiona: podmienię plik przy następnej synchronizacji.")
    save_state(state)
    return True


def repak_path():
    name = "repak.exe" if IS_WIN else "repak"
    for base in [getattr(sys, "_MEIPASS", ""), Path(sys.executable).parent, Path(__file__).resolve().parent.parent / "tools"]:
        candidate = Path(base) / name
        if base and candidate.is_file():
            return str(candidate)
    return shutil.which("repak")


def repak(*args, aes=""):
    exe = repak_path()
    if not exe:
        raise FileNotFoundError("Brak programu repak, wykrywanie nowych tekstów niedostępne")
    command = [exe, *(["--aes-key", aes] if aes else []), *map(str, args)]
    flags = subprocess.CREATE_NO_WINDOW if IS_WIN else 0
    return subprocess.run(command, capture_output=True, timeout=300, check=True, creationflags=flags).stdout


def game_paks_files(paks):
    paks = Path(paks)
    saved = sorted((paks.parent.parent / "Saved" / "Paks").rglob("*.pak"), key=lambda p: p.name, reverse=True)
    return [*saved, *sorted(paks.glob("*.pak"))]


def game_locres(paks):
    locked = False
    for pak in game_paks_files(paks):
        try:
            listing = repak("list", pak, aes=config.GAME_AES_KEY).decode("utf-8", "replace").splitlines()
        except subprocess.CalledProcessError:
            locked = True
            continue
        for path in (p.strip() for p in listing):
            if path.endswith(config.LOCRES_SUFFIX):
                return repak("get", pak, path, aes=config.GAME_AES_KEY)
    if locked:
        raise ValueError("Część plików gry jest zaszyfrowana, a klucz AES nie jest jeszcze ustawiony. Wykrywanie nowych tekstów jest wyłączone.")
    raise ValueError("Nie znaleziono Game.locres w plikach gry.")


def game_build(paks, data):
    match = re.search(r"[0-9A-Za-z._-]{1,64}", read_text(Path(paks) / "version.txt").split(":")[-1])
    return match.group() if match else hashlib.sha256(data).hexdigest()[:16]


def find_missing(paks):
    data = game_locres(paks)
    target = target_pak(paks)
    done = set()
    if target.exists():
        done = {(ns, key, crc) for ns, key, crc, _ in locres.read(repak("get", target, config.LOCRES_PATH))}
    missing = [
        {"hash": string_hash(ns, key, crc, text), "namespace": ns, "key": key, "source_crc": crc, "source": text}
        for ns, key, crc, text in locres.read(data)
        if (ns, key, crc) not in done
        and text.strip()
        and len(text) <= config.MAX_SOURCE_CHARS
        and len(ns) <= config.MAX_ID_CHARS
        and 0 < len(key) <= config.MAX_ID_CHARS
    ]
    return game_build(paks, data), missing


def submit_missing(paks, log):
    state = load_state()
    wait = SUBMIT_COOLDOWN - (time.time() - state.get("last_submit", 0))
    if wait > 0:
        return log(f"Odczekaj {int(wait) + 1} s przed kolejnym wysłaniem tekstów.")
    build, missing = find_missing(paks)
    sent = set(state.get("submitted", []))
    new = [m for m in missing if m["hash"] not in sent]
    batch = new[:config.MAX_BATCH]
    if batch:
        api("POST", "/v1/submit", {"game_build": build, "strings": batch})
        sent.update(m["hash"] for m in batch)
        state["last_submit"] = time.time()
    rest = len(new) - len(batch)
    state.update(
        game_build=build,
        submitted=sorted(sent),
        unsent=rest,
        pending=sorted(m["hash"] for m in missing),
        poll_delay=60,
        next_poll=time.time() + 60,
    )
    save_state(state)
    log(f"Teksty bez tłumaczenia: {len(missing)}, wysłano: {len(batch)}" + (f", reszta ({rest}) za {SUBMIT_COOLDOWN} s." if rest else "."))


def poll(log):
    state = load_state()
    pending = state.get("pending", [])
    if not pending or time.time() < state.get("next_poll", 0):
        return False
    statuses = {}
    for start in range(0, len(pending), config.MAX_STATUS):
        result = api("POST", "/v1/status", {"hashes": pending[start:start + config.MAX_STATUS]})
        statuses.update(result if isinstance(result, dict) else {})
    ready = [h for h in pending if statuses.get(h) == "translated"]
    delay = min(state.get("poll_delay", 60) * 2, 3600)
    state.update(pending=[h for h in pending if statuses.get(h) == "pending"], poll_delay=delay, next_poll=time.time() + delay)
    save_state(state)
    if ready:
        log(f"Serwer przetłumaczył {len(ready)} nowych tekstów.")
    return bool(ready)


def due_sync():
    return time.time() - load_state().get("last_check", 0) >= SYNC_EVERY


def launch(root, app_name):
    if app_name and not APP_NAME.fullmatch(app_name):
        app_name = ""
    if app_name.startswith("steam_"):
        url = f"steam://rungameid/{app_name.removeprefix('steam_')}"
        if IS_WIN:
            os.startfile(url)
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", url])
        else:
            return "Tłumaczenie jest zainstalowane, uruchom grę jak zwykle przez Steam."
    elif IS_WIN and app_name:
        os.startfile(f"com.epicgames.launcher://apps/{app_name}?action=launch&silent=true")
    elif IS_WIN:
        exes = [p for p in Path(root).glob("*.exe") if "crash" not in p.name.lower()]
        if not exes:
            raise FileNotFoundError("Nie znaleziono pliku .exe gry")
        subprocess.Popen([str(exes[0])], cwd=root)
    elif app_name and shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", f"heroic://launch?appName={app_name}&runner=legendary"])
    else:
        return "Tłumaczenie jest zainstalowane, uruchom grę jak zwykle (Steam, Heroic, Lutris)."
    return "Uruchamiam grę..."
