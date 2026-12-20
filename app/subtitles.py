import os
import queue
import re
import sys
import threading
import time
from contextlib import ExitStack

from app.theme import rounded
from common.dialogue import SPEAKER, clean, key
from app import game_process, window_capture

DEBUG = bool(os.environ.get("SPOLSZCZENIE_DEBUG"))
ROI = (0.05, 0.60, 0.95, 1.0)  # gdzie zwykle jest tekst dialogu: ułamki okna gry (x1, y1, x2, y2)
CAPTURE_INTERVAL = 0.08
SLOW_INTERVAL = 0.32
FULL_EVERY = 1.0
MISS_LIMIT = 2
DET_SIDE = 1280
OCR_THREADS = 2
STILL = 4
MAX_JOIN = 4
PARTIAL_MIN = 5
LOOKAHEAD = 4
RED, BORDER, TEXT = "#a3122a", "#ff5c77", "#ffffff"
KEY = "#010203"
MISSING = "\0"


class Matcher:
    def __init__(self, pairs, female=False):
        cleaned = [(clean(en, female), pl) for en, pl in pairs]
        self.exact = {}
        for source, pl in sorted(cleaned, key=lambda pair: (pair[1] is None, "{" in pair[0])):
            k = key(source)
            if k:
                self.exact.setdefault(k, clean(pl, female) if pl is not None else MISSING + source)
        self.order, self.pos = [], {}
        for source, _ in cleaned:
            k = key(source)
            if k in self.exact and k not in self.pos:
                self.pos[k] = len(self.order)
                self.order.append(k)
        self.first_words = {}
        for source, _ in cleaned:
            words = source.split()
            if len(words) > 1:
                first, full = key(words[0]), key(source)
                if first and full:
                    self.first_words.setdefault(first, set()).add(full)
        self.long = [k for k in self.exact if len(k) >= 8]
        self.translated = sum(not v.startswith(MISSING) for v in self.exact.values())
        self.cursor = -1

    def __len__(self):
        return len(self.exact)

    def predict(self, k):
        """Kwestie idą po kolei: początek tekstu, który gra dopiero pisze, rozpoznajemy po następnych kwestiach."""
        if not k:
            return None
        options = self.first_words.get(k, ())
        if self.cursor >= 0:
            following = self.order[self.cursor + 1:self.cursor + 1 + LOOKAHEAD]
            matches = [item for item in following if item in options]
            if len(matches) == 1:
                return matches[0]
        if len(options) == 1:
            return next(iter(options))
        if self.cursor < 0 or len(k) < PARTIAL_MIN:
            return None
        for cand in self.order[self.cursor:self.cursor + 1 + LOOKAHEAD]:
            if len(cand) > len(k) and cand.startswith(k):
                return cand
        return None

    def find(self, text):
        k = key(text)
        if k in self.exact:
            return self.exact[k], 101, k, False
        cand = self.predict(k)
        if cand:
            return self.exact[cand], 100, cand, True
        if len(k) >= 8 and self.long:
            from rapidfuzz import fuzz, process
            hit = process.extractOne(k, self.long, scorer=fuzz.ratio, score_cutoff=88)
            return (self.exact[hit[0]], hit[1], hit[0], False) if hit else None
        return None

    def translate(self, lines, span=None, details=False):
        found = []
        for i in range(len(lines)):
            for n in range(1, min(MAX_JOIN, len(lines) - i) + 1):
                hit = self.find(" ".join(t for t, _ in lines[i:i + n]))
                if details and not hit and self.cursor < 0:
                    prefix = key(" ".join(t for t, _ in lines[i:i+n]))
                    if len(prefix) >= PARTIAL_MIN:
                        candidates = (k for k in self.long if k.startswith(prefix))
                        first = next(candidates, None)
                        if first and next(candidates, None) is None:
                            hit = self.exact[first], 100, first, True
                if hit:
                    found.append((hit[1], n, i, hit[0], hit[2], hit[3]))
        out, used = [], set()
        for _, n, i, text, k, partial in sorted(found, key=lambda f: (-f[0], -f[1])):
            if used.isdisjoint(range(i, i + n)):
                used.update(range(i, i + n))
                boxes = [b for _, b in lines[i:i + n]]
                box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
                if partial and span and not details:
                    box = (box[0], box[1], max(box[2], span[1]), box[3])
                if details:
                    visible = len(key(" ".join(t for t, _ in lines[i:i+n])))
                    text = (text, k, min(1, visible / len(k)) if partial else 1)
                out.append((i, text, box, sum(b[3] - b[1] for b in boxes) / n, k))
        out.sort(key=lambda o: o[0])
        if out:
            self.cursor = self.pos.get(out[-1][4], self.cursor)
        return [(text, box, h) for _, text, box, h, _ in out]


class GameWindow:
    """Finds the focused Silver Palace window. poll() -> False (game not focused), None (unknown: pause capture) or (x, y, w, h)."""

    def __init__(self):
        self.window = None
        self.game_dir = None

    @staticmethod
    def is_game(title):
        name = re.sub(r"[^a-z0-9]", "", title.lower())
        return "silverpalace" in name and not any(x in name for x in ("spolszczenie", "polishtranslation", "launcher"))

    def poll(self):
        return self.windows() if sys.platform == "win32" else self.linux()

    def windows(self):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = wintypes.HWND(user32.GetForegroundWindow())
        if not hwnd or user32.IsIconic(hwnd):
            return False
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 256)
        if not self.is_game(title.value):
            return False
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not game_process.owns_game(pid.value, self.game_dir):
            return False
        self.window = hwnd.value
        rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        return (origin.x, origin.y, rect.right, rect.bottom) if rect.right > 64 and rect.bottom > 64 else False

    def linux(self):
        import subprocess
        try:
            out = subprocess.run(["xdotool", "getactivewindow", "getwindowname", "getwindowpid", "getwindowgeometry", "--shell"],
                                 capture_output=True, text=True, errors="replace", timeout=2,
                                 env=window_capture.desktop_env())
        except FileNotFoundError as error:
            raise ValueError("Brak xdotool. Zainstaluj go, aby wykrywać okno gry.") from error
        except subprocess.TimeoutExpired:
            return None
        if out.returncode != 0:
            return False
        lines = out.stdout.splitlines()
        if len(lines) < 2 or not self.is_game(lines[0]):
            return False
        geo = dict(line.split("=", 1) for line in lines[1:] if "=" in line)
        try:
            if not game_process.owns_game(int(lines[1]), self.game_dir):
                return False
            self.window = int(geo["WINDOW"], 0)
            x, y, w, h = (int(geo[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
        except (KeyError, ValueError):
            return None
        return (x, y, w, h) if w > 64 and h > 64 else False


class Reader(threading.Thread):
    """Two threads: capture (mss, change detection) and OCR (ROI first, whole window as a fallback).
    The UI thread only receives finished results through on_text."""

    def __init__(self, matcher, on_text, on_error, blank=None, excluded=None):
        super().__init__(daemon=True)
        self.matcher, self.on_text, self.on_error = matcher, on_text, on_error
        self.blank, self.excluded = blank, excluded or (lambda: True)
        self.stopped = threading.Event()
        self.jobs = queue.Queue(maxsize=1)
        self.showing = False
        self.game = GameWindow()
        self.capture = None
        self.retry_composite = 0
        self.generation = 0
        self.retry_ocr = threading.Event()

    def stop(self):
        self.stopped.set()

    @staticmethod
    def lines(result, ox=0, oy=0):
        found = []
        for box, text, *_ in result or []:
            xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
            x1, x2 = min(xs), max(xs)
            speaker = SPEAKER.match(text)
            if speaker and len(text) > speaker.end():
                x1 += (x2 - x1) * speaker.end() / len(text)
                text = text[speaker.end():]
            found.append((round(min(ys) / 12), min(xs), text, (x1 + ox, min(ys) + oy, x2 + ox, max(ys) + oy)))
        return [(text, box) for _, _, text, box in sorted(found)]

    @staticmethod
    def thumb(image):
        import numpy as np
        h, w = image.shape[0] // 4 // 16 * 16, image.shape[1] // 4 // 16 * 16
        return image[:h * 4:4, :w * 4:4, :3].astype(np.int16).sum(axis=2) // 3 if h >= 16 and w >= 16 else None

    @staticmethod
    def changed(old, new):
        if old is None or new is None or old.shape != new.shape:
            return True
        diff = abs(new - old)
        h, w = diff.shape
        return diff.reshape(h // 16, 16, w // 16, 16).mean(axis=(1, 3)).max() >= STILL

    def emit(self, found):
        self.showing = bool(found)
        self.on_text(found)

    def close_capture(self):
        if self.capture:
            self.capture.close()
            self.capture = None

    def grab(self, sct, rect):
        import numpy as np
        x, y, width, height = rect
        if sys.platform == "win32":
            try:
                if self.blank and self.blank(True) is False:
                    return None
                shot = sct.grab({"left": x, "top": y, "width": width, "height": height})
                return np.asarray(shot), (shot.left, shot.top)
            finally:
                if self.blank:
                    self.blank(False)

        if time.monotonic() >= self.retry_composite:
            try:
                if not self.capture:
                    self.capture = window_capture.Composite(self.game.window)
                frame = self.capture.grab(width, height)
                if frame[:, :, :3].any():
                    return frame, (x, y)
                raise OSError("XComposite zwrócił czarny obraz.")
            except OSError as error:
                if DEBUG:
                    print(error, flush=True)
                self.close_capture()
                self.retry_composite = time.monotonic() + 30
        frame = window_capture.spectacle(width, height)
        if self.game.poll() != rect or self.game.window != self.active_window:
            return None
        return frame, (x, y)

    def run(self):
        try:
            self.active_window = None
            started = False
            last_roi = last_full = None
            last_grab, failures = 0.0, 0
            previous = None
            with ExitStack() as stack:
                stack.callback(self.close_capture)
                sct = None
                if sys.platform == "win32":
                    import mss
                    sct = stack.enter_context(mss.mss())
                while not self.stopped.is_set():
                    rect = self.game.poll()
                    if DEBUG and rect != getattr(self, "_rect", 0):
                        self._rect = rect
                        print(f"OKNO GRY: {rect} (False = aktywne okno to nie gra, None = nieznane)", flush=True)
                    if previous != rect or self.active_window != self.game.window:
                        self.generation += 1
                        previous = rect
                        self.active_window = self.game.window
                        self.close_capture()
                        self.retry_composite = 0
                        last_roi = last_full = None
                        if self.showing:
                            self.emit([])
                    if not rect:
                        self.stopped.wait(1)
                        continue
                    if not started:
                        threading.Thread(target=self.ocr_loop, daemon=True).start()
                        started = True
                    if sys.platform == "win32" and self.showing and not self.excluded() and time.monotonic() - last_grab < SLOW_INTERVAL:
                        self.stopped.wait(CAPTURE_INTERVAL)
                        continue
                    last_grab = time.monotonic()
                    try:
                        result = self.grab(sct, rect)
                        if result is None:
                            self.stopped.wait(CAPTURE_INTERVAL)
                            continue
                        frame, origin = result
                        failures = 0
                    except ValueError:
                        raise
                    except Exception:
                        failures += 1
                        if failures >= 3:
                            raise
                        self.stopped.wait(1)
                        continue
                    h, w = frame.shape[:2]
                    box = (int(w * ROI[0]), int(h * ROI[1]), int(w * ROI[2]), int(h * ROI[3]))
                    roi = self.thumb(frame[box[1]:box[3], box[0]:box[2]])
                    full = self.thumb(frame)
                    roi_changed, full_changed = self.changed(last_roi, roi), self.changed(last_full, full)
                    last_roi, last_full = roi, full
                    if self.retry_ocr.is_set():
                        self.retry_ocr.clear()
                        roi_changed = full_changed = True
                    if roi_changed or full_changed:
                        try:
                            pending = self.jobs.get_nowait()
                            if pending[0] == self.generation:
                                roi_changed |= pending[-2]
                                full_changed |= pending[-1]
                        except queue.Empty:
                            pass
                        self.jobs.put((self.generation, frame, origin, box, roi_changed, full_changed))
                    self.stopped.wait(CAPTURE_INTERVAL)
        except Exception as error:
            self.stopped.set()
            self.on_error(error)

    def load_engine(self):
        from rapidocr_onnxruntime import RapidOCR
        try:
            return RapidOCR(intra_op_num_threads=OCR_THREADS, inter_op_num_threads=1,
                            det_limit_side_len=DET_SIDE, det_limit_type="max")
        except Exception:
            return RapidOCR()

    def read(self, engine, image, ox, oy, span):
        import numpy as np
        result, _ = engine(np.ascontiguousarray(image[:, :, :3]), use_cls=False)
        lines = self.lines(result, ox, oy)
        if DEBUG:
            print(f"OCR {image.shape[1]}x{image.shape[0]}: {[t for t, _ in lines]}", flush=True)
        return self.matcher.translate(lines, span, details=True)

    def ocr_loop(self):
        try:
            engine = self.load_engine()
            misses, last_full, full_cost = 0, 0.0, 0.0
            full_match = False
            last_generation = None
            while not self.stopped.is_set():
                try:
                    generation, frame, (ox, oy), box, roi_changed, full_changed = self.jobs.get(timeout=0.2)
                except queue.Empty:
                    continue
                if generation != self.generation:
                    continue
                if last_generation != generation:
                    last_generation = generation
                    full_match, misses, last_full = False, 0, 0.0
                found, ran = [], False
                if roi_changed:
                    ran = True
                    found = self.read(engine, frame[box[1]:box[3], box[0]:box[2]], ox + box[0], oy + box[1], (ox + box[0], ox + box[2]))
                now = time.monotonic()
                if found:
                    full_match = False
                if not found and full_changed and (full_match or (
                        not self.showing and now - last_full >= max(FULL_EVERY, 3 * full_cost))):
                    ran = True
                    found = self.read(engine, frame, ox, oy, (ox + frame.shape[1] * ROI[0], ox + frame.shape[1] * ROI[2]))
                    last_full = time.monotonic()
                    full_cost = last_full - now
                    full_match = bool(found) or self.showing
                if self.stopped.is_set() or not ran or generation != self.generation:
                    continue
                if found:
                    misses = 0
                    self.emit(found)
                else:
                    misses += 1
                    if self.showing:
                        if misses >= MISS_LIMIT:
                            full_match = False
                            self.emit([])
                        else:
                            self.retry_ocr.set()
        except Exception as error:
            self.stopped.set()
            self.on_error(error)


class Bubbles:

    def __init__(self, root, family):
        self.root, self.family, self.pool, self.shown = root, family, [], []
        self.excluded = sys.platform == "win32"
        self.hidden = self.pressed = False
        self.progress = {}
        self.timer = None
        self.next_letter = 0.0
        self.display = None
        if not self.excluded:
            import ctypes as c
            try:
                self.x = c.CDLL("libX11.so.6")
                self.fix = c.CDLL("libXfixes.so.3")
                self.x.XOpenDisplay.restype = c.c_void_p
                self.display = c.c_void_p(self.x.XOpenDisplay(None))
            except OSError:
                pass

    def left_down(self):
        import ctypes as c
        if sys.platform == "win32":
            return bool(c.windll.user32.GetAsyncKeyState(1) & 0x8001)
        if self.display:
            values = [c.c_ulong() for _ in range(7)]
            self.x.XQueryPointer(self.display, self.root.winfo_id(), *(c.byref(v) for v in values))
            return bool(values[-1].value & 256)
        return False

    def animate(self):
        if not self.shown:
            return
        down = self.left_down()
        now = time.monotonic()
        advance = now >= self.next_letter
        if advance:
            self.next_letter = now + 0.019
        pending = False
        for (_, canvas), ((text, source, fraction), _, _) in zip(self.pool, self.shown):
            count = self.progress.get(source, 0)
            target = max(1, round(len(text) * fraction))
            if down and not self.pressed:
                count = len(text)
            elif advance and count < target:
                count += max(1, (target - count) // 6)
            pending |= count < len(text)
            if count != self.progress.get(source, 0):
                self.progress[source] = count
                canvas.itemconfigure("translation", text=text[:count])
        self.pressed = down
        self.timer = self.root.after(4 if pending else 35, self.animate)


    def make(self):
        import tkinter as tk
        bg = KEY if sys.platform == "win32" else RED
        win = tk.Toplevel(self.root, bg=bg)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        canvas = tk.Canvas(win, bg=bg, highlightthickness=0, bd=0)
        canvas.pack()
        if sys.platform == "win32":
            import ctypes
            win.attributes("-transparentcolor", KEY)
            win.update_idletasks()
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(win.winfo_id())
            user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x80000 | 0x20 | 0x80 | 0x08000000)
            if not user32.SetWindowDisplayAffinity(hwnd, 0x11):
                self.excluded = False
        elif self.display:
            win.update_idletasks()
            region = self.fix.XFixesCreateRegion(self.display, None, 0)
            for xid in (win.winfo_id(), int(win.frame(), 0)):
                self.fix.XFixesSetWindowShapeRegion(self.display, xid, 2, 0, 0, region)
            self.fix.XFixesDestroyRegion(self.display, region)
            self.x.XFlush(self.display)
        return win, canvas

    def draw(self, win, canvas, text, box, line_h):
        x1, y1, x2, y2 = box
        pad = max(6, int(line_h * 0.3))
        canvas.delete("all")
        item = canvas.create_text(pad, pad, anchor="nw", tags="translation", text=text, fill=TEXT, width=max(x2 - x1, 160),
                                  font=(self.family, -max(13, int(line_h * 0.7)), "bold"))
        w = int(max(canvas.bbox(item)[2], x2 - x1) + pad * 2)
        h = int(max(canvas.bbox(item)[3], y2 - y1) + pad * 2)
        canvas.configure(width=w, height=h)
        canvas.tag_lower(canvas.create_polygon(rounded(1, 1, w - 1, h - 1, min(18, h // 2)), smooth=True, fill=RED, outline=BORDER, width=2))
        win.geometry(f"{w}x{h}+{int(x1 - pad)}+{int(y1 - pad)}")
        if not self.hidden:
            win.deiconify()
            win.lift()

    def show(self, found):
        if found == self.shown:
            return
        start = not self.shown and found
        self.progress = {src: self.progress.get(src, 0) for (_, src, _), _, _ in found}
        self.shown = found
        while len(self.pool) < len(found):
            self.pool.append(self.make())
        for (win, canvas), ((text, src, _), box, line_h) in zip(self.pool, found):
            self.draw(win, canvas, text, box, line_h)
            canvas.itemconfigure("translation", text=text[:self.progress[src]])
        for win, _ in self.pool[len(found):]:
            win.withdraw()
        if not found and self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if start:
            self.pressed = self.left_down()
            self.animate()

    def hide(self):
        self.show([])

    def blank(self, hidden):
        self.hidden = hidden
        for win, _ in self.pool[:len(self.shown)]:
            if hidden:
                win.withdraw()
            else:
                win.deiconify()
                win.lift()
