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
