"""Read an X11/XWayland client surface, independently of windows covering it."""
import ctypes as c
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def desktop_env():
    env = os.environ.copy()
    # PyInstaller puts bundled libraries ahead of the desktop's own Qt libraries.
    if getattr(sys, "frozen", False):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def spectacle(width, height):
    import numpy as np
    from PIL import Image

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "game.png"
        try:
            subprocess.run(["spectacle", "-b", "-n", "-a", "-e", "-S", "-o", str(path)],
                           env=desktop_env(), capture_output=True, timeout=10, check=True)
        except FileNotFoundError as exc:
            raise ValueError("Brak Spectacle. Sprawdź obsługę XComposite lub zainstaluj Spectacle w KDE.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Spectacle nie odpowiedział podczas przechwytywania okna gry.") from exc
        with Image.open(path) as image:
            if image.size != (width, height):
                image = image.resize((width, height))
            return np.frombuffer(image.convert("RGB").tobytes("raw", "BGRX"), dtype=np.uint8).reshape(height, width, 4)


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
