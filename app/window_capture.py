"""Read an X11/XWayland client surface, independently of windows covering it."""
import ctypes as c
import os
import re
import subprocess
import sys


def desktop_env():
    env = os.environ.copy()
    # PyInstaller puts bundled libraries ahead of the desktop's own Qt libraries.
    if getattr(sys, "frozen", False):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def monitors():
    """(x, y, width, height, primary) of each monitor of the desktop."""
    try:
        out = subprocess.run(["xrandr", "--listactivemonitors"], capture_output=True, text=True,
                             timeout=2, env=desktop_env()).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = []
    for line in out.splitlines():
        m = re.search(r"\+?(\*?)\S*\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", line)
        if m:
            found.append((int(m[4]), int(m[5]), int(m[2]), int(m[3]), bool(m[1])))
    return found


def screen_for(width, height):
    """The monitor that a fullscreen window of this size covers."""
    found = monitors()
    for x, y, w, h, _ in found:
        if (w, h) == (width, height):
            return x, y, w, h
    for x, y, w, h, primary in found:
        if primary:
            return x, y, w, h
    return found[0][:4] if found else None


def gamescope_node(pid):
    """The PipeWire node on which this gamescope shares its picture."""
    import json
    try:
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=3, env=desktop_env()).stdout
        objects = json.loads(out)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    props = {o.get("id"): (o.get("info") or {}).get("props") or {} for o in objects}
    nodes = [i for i, p in props.items() if p.get("node.name") == "gamescope" and p.get("media.class") == "Video/Source"]
    for node in nodes:
        client = props.get(props[node].get("client.id"), {})
        if str(client.get("application.process.id") or client.get("pipewire.sec.pid")) == str(pid):
            return node
    return nodes[0] if len(nodes) == 1 else None


class Portal:
    """One bounded shared frame. The producer waits for the next request."""

    def __init__(self, window, width, height, left, top, node=None):
        import mmap
        from app.theme import asset
        self.window = window
        self.size = width, height
        self.shape = (height-top, width-left, 4)
        self.pending = False
        self.node = node
        fd = os.memfd_create("sp-capture")
        try:
            os.ftruncate(fd, (height-top)*(width-left)*4)
            self.frame = mmap.mmap(fd, 0)
            self.process = subprocess.Popen(
                ["/usr/bin/python3", "-I", str(asset("portal_capture.py")),
                 *map(str, (fd, width, height, left, top)), *([str(node)] if node is not None else [])],
                env=desktop_env(), pass_fds=(fd,), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=None if os.environ.get("SPOLSZCZENIE_DEBUG") else subprocess.DEVNULL, text=True, bufsize=1)
        finally:
            os.close(fd)
        try:
            os.setpriority(os.PRIO_PROCESS, self.process.pid, 10)
        except OSError:
            pass

    def grab(self, stopped):
        import numpy as np
        import select
        import time

        try:
            if not self.pending:
                self.process.stdin.write("frame\n")
                self.pending = True
                self.deadline = time.monotonic() + (10 if self.node is not None else 120)
            while not stopped.is_set():
                if time.monotonic() >= self.deadline:
                    raise ValueError("gamescope nie wysyła obrazu przez PipeWire." if self.node is not None
                                     else "Upłynął czas wyboru okna gry w KDE.")
                if select.select([self.process.stdout], [], [], .15)[0]:
                    status = self.process.stdout.readline().strip()
                    self.pending = False
                    if status == "wait":
                        return None
                    if status == "ok":
                        return np.ndarray(self.shape, dtype=np.uint8, buffer=self.frame).copy()
                    if status.startswith("error "):
                        raise ValueError(self.missing(status[6:]))
                    break
        except BrokenPipeError:
            pass
        if not stopped.is_set():
            raise ValueError("Nie udało się odczytać obrazu z gamescope. Do /usr/bin/python3 potrzebne są PyGObject i GStreamer "
                             "z wtyczką PipeWire. Na Archu zainstaluj: python-gobject gst-plugin-pipewire."
                             if self.node is not None else
                             "Nie udało się uruchomić PipeWire. Sprawdź GStreamer, PyGObject i portal KDE.")

    def missing(self, error):
        if self.node is not None and ("No module named" in error or "pipewiresrc" in error or "Namespace" in error):
            return ("Do czytania obrazu z gamescope brakuje PyGObject albo wtyczki PipeWire do GStreamera "
                    f"dla /usr/bin/python3 ({error}). Na Archu zainstaluj: python-gobject gst-plugin-pipewire.")
        return "PipeWire: " + error

    def pause(self):
        try:
            self.process.stdin.write("pause\n")
        except BrokenPipeError:
            pass

    def close(self):
        p = self.process
        try:
            p.stdin.close()
        except BrokenPipeError:
            pass
        try:
            p.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        p.stdout.close()
        self.frame.close()


class Composite:
    """One private XCB connection per active window. X errors stay local to it."""

    def __init__(self, window):
        self.window = window
        self.x = x = c.CDLL("libxcb.so.1")
        self.ext = ext = c.CDLL("libxcb-composite.so.0")
        self.free = c.CDLL(None).free
        self.free.argtypes = [c.c_void_p]
        self.free.restype = None
        x.xcb_connect.restype = c.c_void_p
        x.xcb_request_check.restype = c.c_void_p
        x.xcb_get_image_reply.restype = c.c_void_p
        x.xcb_generate_id.restype = c.c_uint32
        ext.xcb_composite_query_version_reply.restype = c.c_void_p
        self.conn = c.c_void_p(x.xcb_connect(None, None))
        try:
            if not self.conn or x.xcb_connection_has_error(self.conn):
                raise OSError("Brak połączenia z X11.")
            cookie = ext.xcb_composite_query_version(self.conn, 0, 4)
            version = ext.xcb_composite_query_version_reply(self.conn, cookie, None)
            if not version:
                raise OSError("Brak rozszerzenia XComposite.")
            major, minor = (c.c_uint32 * 2).from_address(version + 8)
            self.free(version)
            if (major, minor) < (0, 2):
                raise OSError("XComposite wymaga wersji 0.2 lub nowszej.")
            self.check(ext.xcb_composite_redirect_window_checked(self.conn, window, 0))
        except Exception:
            self.close()
            raise

    def close(self):
        if self.conn:
            self.x.xcb_disconnect(self.conn)
            self.conn = None

    def check(self, cookie):
        error = self.x.xcb_request_check(self.conn, cookie)
        if error:
            code = c.c_ubyte.from_address(error + 1).value
            self.free(error)
            raise OSError(f"XComposite: błąd X11 nr {code}.")
        if self.x.xcb_connection_has_error(self.conn):
            raise OSError("Utracono połączenie z X11.")

    def grab(self, width, height, left=0, top=0):
        import numpy as np

        x, conn = self.x, self.conn
        # The backing pixmap changes when the game resizes or remaps its window.
        pixmap = x.xcb_generate_id(conn)
        self.check(self.ext.xcb_composite_name_window_pixmap_checked(conn, self.window, pixmap))
        try:
            cookie = x.xcb_get_image(conn, 2, pixmap, left, top, width, height, 0xffffffff)
            error = c.c_void_p()
            reply = x.xcb_get_image_reply(conn, cookie, c.byref(error))
            if error:
                self.free(error)
            if not reply:
                raise OSError("XComposite nie zwrócił obrazu okna.")
            try:
                # The X11 GetImage reply has a 32-byte header, length in 4-byte units.
                depth = c.c_ubyte.from_address(reply + 1).value
                length = c.c_uint32.from_address(reply + 4).value
                if depth not in (24, 32) or length != width * height or sys.byteorder != "little":
                    raise OSError("Nieobsługiwany format obrazu X11.")
                data = c.string_at(reply + 32, length * 4)
                return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 4)
            finally:
                self.free(reply)
        finally:
            x.xcb_free_pixmap(conn, pixmap)
            x.xcb_flush(conn)
