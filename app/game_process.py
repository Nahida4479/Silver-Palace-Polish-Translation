"""Identify the client owning the active window on Windows and under Proton."""
import os
from pathlib import Path
import re
import sys


def windows_image(pid):
    import ctypes as c
    from ctypes import wintypes as w
    kernel = c.windll.kernel32
    kernel.OpenProcess.restype = w.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = w.DWORD(32768)
        path = c.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(w.HANDLE(handle), 0, path, c.byref(size)):
            return path.value
        return ""
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


def linux_image(pid):
    proc = Path("/proc") / str(pid)
    args = (proc / "cmdline").read_bytes().split(b"\0")
    binary = os.readlink(proc / "exe")
    if Path(binary).name.lower().startswith(("wine", "proton")):
        for arg in args[:3]:
            name = os.fsdecode(arg).strip('"')
            if name.lower().endswith(".exe"):
                return name
    return binary


def matches(image, game_dir=None):
    path = image.replace("\\", "/").casefold()
    name = path.rsplit("/", 1)[-1].replace(" ", "")
    if re.fullmatch(r"silverpalace(?:-win(?:32|64)-shipping)?(?:\.exe)?", name):
        return True
    if not game_dir or not name.endswith("-shipping.exe"):
        return False
    # Proton can map the installation to a different drive letter.
    folder = Path(game_dir).name.casefold()
    return f"/{folder}/binaries/" in path


def owns_game(pid, game_dir=None):
    if pid <= 0 or pid == os.getpid():
        return False
    try:
        image = windows_image(pid) if sys.platform == "win32" else linux_image(pid)
        return matches(image, game_dir)
    except OSError:
        return False


def describe(pid):
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError as error:
        return f"brak dostępu do /proc/{pid}: {error.strerror}"


GAMESCOPE_TOOLS = ("gamescopereaper", "gamescopestream", "gamescopectl", "gamescope-type")


def is_gamescope(pid):
    """gamescope itself, not the gamescopereaper that it starts the game with."""
    try:
        name = Path(os.readlink(f"/proc/{pid}/exe")).name
    except OSError:
        return False
    return name.startswith("gamescope") and not name.startswith(GAMESCOPE_TOOLS)


def runs_game_under(root, game_dir=None):
    """gamescope shows the game in its own window. Look for the game among its children."""
    children = {}
    for pid, parent in process_tree().items():
        children.setdefault(parent, []).append(pid)
    stack, seen = [root], {root}
    while stack:
        for child in children.get(stack.pop(), ()):
            if child in seen:
                continue
            seen.add(child)
            try:
                if matches(linux_image(child), game_dir):
                    return True
            except OSError:
                pass
            stack.append(child)
    return False


def process_tree():
    parents = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            parents[int(entry.name)] = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
    return parents


def gamescope_game(game_dir=None):
    """The gamescope process that runs the game, or None."""
    parents = process_tree()
    for pid in parents:
        try:
            if not matches(linux_image(pid), game_dir):
                continue
        except OSError:
            continue
        seen, parent = {pid}, parents.get(pid)
        while parent and parent not in seen:
            if is_gamescope(parent):
                return parent
            seen.add(parent)
            parent = parents.get(parent)
    return None


def gamescope_options(pid):
    """gamescope's own options, without the command it starts."""
    try:
        args = [os.fsdecode(a) for a in (Path("/proc") / str(pid) / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")[1:]]
    except OSError:
        return []
    return args[:args.index("--")] if "--" in args else args


WITH_VALUE = "whrmSFWHsoORTC"


def gamescope_output(options):
    """(fullscreen, output width, output height) from gamescope's options, read as getopt does."""
    found, full = {}, False
    args = iter(options)
    for arg in args:
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            if name == "fullscreen":
                full = True
            elif name in ("output-width", "output-height"):
                found[name[7]] = value if eq else next(args, "")
            continue
        if not arg.startswith("-") or arg == "-":
            continue
        flags = arg[1:]
        for i, flag in enumerate(flags):
            if flag == "f":
                full = True
            if flag in WITH_VALUE:
                value = flags[i + 1:] or next(args, "")
                if flag in "WH":
                    found["w" if flag == "W" else "h"] = value
                break
    size = []
    for key in "wh":
        try:
            size.append(int(found[key]))
        except (KeyError, ValueError):
            size.append(None)
    return full, *size
