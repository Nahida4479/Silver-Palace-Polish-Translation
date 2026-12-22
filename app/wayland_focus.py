"""Which window is in front on Wayland, where X11 tools cannot see native windows."""
import json
import os
import subprocess
import threading
import time

from app import window_capture


class Focus:
    """active() -> pid of the window in front, or None when this desktop does not tell."""

    def __init__(self):
        self.desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        self.process = None
        self.pid = None
        self.known = False
        self.failed = False
        self.cache = (0.0, None)

    def active(self):
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            return self.cached(self.hyprland)
        if os.environ.get("SWAYSOCK"):
            return self.cached(self.sway)
        if "kde" in self.desktop:
            return self.kwin()
        return None

    def cached(self, ask):
        now = time.monotonic()
        if now - self.cache[0] > .4:
            try:
                self.cache = (now, ask())
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self.cache = (now, None)
        return self.cache[1]

    @staticmethod
    def hyprland():
        out = subprocess.run(["hyprctl", "activewindow", "-j"], capture_output=True, text=True, timeout=1,
                             env=window_capture.desktop_env()).stdout
        return int(json.loads(out or "{}").get("pid", 0)) or 0

    @staticmethod
    def sway():
        out = subprocess.run(["swaymsg", "-t", "get_tree"], capture_output=True, text=True, timeout=1,
                             env=window_capture.desktop_env()).stdout
        stack = [json.loads(out)]
        while stack:
            node = stack.pop()
            if node.get("focused"):
                return int(node.get("pid") or 0)
            stack.extend(node.get("nodes", []) + node.get("floating_nodes", []))
        return 0

    def kwin(self):
        if self.failed:
            return None
        if self.process is None:
            from app.theme import asset
            try:
                self.process = subprocess.Popen(
                    ["/usr/bin/python3", "-I", str(asset("kwin_focus.py"))], env=window_capture.desktop_env(),
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=None if os.environ.get("SPOLSZCZENIE_DEBUG") else subprocess.DEVNULL, text=True, bufsize=1)
            except OSError:
                self.failed = True
                return None
            threading.Thread(target=self.listen, args=(self.process,), daemon=True).start()
        if self.process.poll() is not None:
            self.failed = True
            return None
        return self.pid if self.known else None

    def listen(self, process):
        for line in process.stdout:
            self.read(line)
        self.failed = True

    def read(self, line):
        pid, _, _ = line.rstrip("\n").partition("\t")
        if pid.lstrip("-").isdigit():
            self.pid, self.known = int(pid), True

    def close(self):
        if self.process and self.process.poll() is None:
            try:
                self.process.stdin.close()
                self.process.wait(2)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
