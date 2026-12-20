import os
import queue
import re
import sys
import threading
import time
from bisect import bisect_left
from contextlib import ExitStack

from app import bubble_style
from common.dialogue import SPEAKER, clean, key
from app import game_process, window_capture

DEBUG = bool(os.environ.get("SPOLSZCZENIE_DEBUG"))
ROI = (0.14, 0.65, 0.86, 0.94)  # gdzie zwykle jest tekst dialogu: ułamki okna gry (x1, y1, x2, y2)
CAPTURE_INTERVAL = 0.115
SLOW_INTERVAL = 0.32
MISS_GRACE = 0.75
REAPPEAR_GUARD = 1.5
RECHECK_INTERVAL = 1.5
DET_SIDE = 960
OCR_THREADS = 1
STILL = 4
MAX_JOIN = 4
PARTIAL_MIN = 5
LOOKAHEAD = 4
RED = "#240e1e"
KEY = "#010203"
MISSING = "\0"
UI_LABELS = {
    "progress", "stars", "ongoing project", "brainstorm", "thought experiment",
    "settings", "controls", "graphics", "display", "audio", "account", "language",
    "key bindings", "restore defaults", "reset", "apply", "save changes", "cancel",
    "confirm", "back", "function wheel", "open phase plan", "give gift", "switch visitor",
    "alt", "ctrl", "shift", "tab", "esc", "space", "spacebar", "lmb", "rmb",
}
HUD_ACTIONS = {"enter", "exit", "jump", "dash", "walk", "grab", "inspect", "summon mount"}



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
        self.prefixes = sorted(self.exact)
        self.translated = sum(not v.startswith(MISSING) for v in self.exact.values())
        self.cursor = -1

    def __len__(self):
        return len(self.exact)

    def predict(self, k):
        """Only meaningful word prefixes can start a predicted dialogue."""
        if not k or not any(c.isalpha() for c in k):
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

    def find(self, text, early=False):
        k = key(text)
        if k in self.exact:
            return self.exact[k], 101, k, False
        cand = self.predict(k)
        if cand:
            return self.exact[cand], 100, cand, True
        if early and len(k) >= PARTIAL_MIN and any(c.isalpha() for c in k):
            # Search the entire index even after a scene jump, before fuzzy matching.
            pos = bisect_left(self.prefixes, k)
            if pos < len(self.prefixes) and self.prefixes[pos].startswith(k):
                if pos + 1 == len(self.prefixes) or not self.prefixes[pos + 1].startswith(k):
                    cand = self.prefixes[pos]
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
                hit = self.find(" ".join(t for t, _ in lines[i:i + n]), early=details)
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
    """Two threads: capture the dialogue region and recognize its text.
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
        left, top, right, bottom = self.dialogue_bounds(width, height)
        w, h = right - left, bottom - top
        origin = x + left, y + top
        if sys.platform == "win32":
            try:
                if self.blank and self.blank(True) is False:
                    return None
                shot = sct.grab({"left": origin[0], "top": origin[1], "width": w, "height": h})
                return np.asarray(shot), (shot.left, shot.top)
            finally:
                if self.blank:
                    self.blank(False)

        if time.monotonic() >= self.retry_composite:
            try:
                if not self.capture:
                    self.capture = window_capture.Composite(self.game.window)
                frame = self.capture.grab(w, h, left, top)
                if frame[::4, ::4, :3].any() or frame[:, :, :3].any():
                    return frame, origin
                raise OSError("XComposite zwrócił czarny obraz.")
            except OSError as error:
                if DEBUG:
                    print(error, flush=True)
                self.close_capture()
                self.retry_composite = time.monotonic() + 30
        frame = window_capture.spectacle(width, height)
        if self.game.poll() != rect or self.game.window != self.active_window:
            return None
        return frame[top:bottom, left:right].copy(), origin

    def run(self):
        try:
            self.active_window = None
            started = False
            last_roi = None
            last_read = 0.0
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
                        last_roi = None
                        if self.showing:
                            self.emit([])
                    if not rect:
                        self.stopped.wait(0.35)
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
                        image, offset = result
                        failures = 0
                    except ValueError:
                        raise
                    except Exception:
                        failures += 1
                        if failures >= 3:
                            raise
                        self.stopped.wait(1)
                        continue
                    roi = self.thumb(image)
                    now = time.monotonic()
                    if self.changed(last_roi, roi) or self.retry_ocr.is_set() or now - last_read >= RECHECK_INTERVAL:
                        self.retry_ocr.clear()
                        last_read, last_roi = now, roi
                        try:
                            self.jobs.get_nowait()
                        except queue.Empty:
                            pass
                        self.jobs.put((self.generation, image, offset))
                    delay = 0.4 if sys.platform != "win32" and self.capture is None else CAPTURE_INTERVAL
                    self.stopped.wait(delay)
        except Exception as error:
            self.stopped.set()
            self.on_error(error)

    def load_engine(self):
        import cv2
        from rapidocr_onnxruntime import RapidOCR
        cv2.setNumThreads(1)
        try:
            return RapidOCR(intra_op_num_threads=OCR_THREADS, inter_op_num_threads=1,
                            det_limit_side_len=DET_SIDE, det_limit_type="max")
        except Exception:
            return RapidOCR()

    @staticmethod
    def dialogue_bounds(width, height):
        return tuple(int(f * size) for f, size in zip(ROI, (width, height, width, height)))

    @staticmethod
    def panel(found, image, ox, oy):
        if not found:
            return []
        h, w = image.shape[:2]
        boxes = [item[1] for item in found]
        original = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes))
        box = (ox, oy, ox+w, oy+h, *original)
        rows = [item[0] for item in found]
        text = "\n".join(row[0] for row in rows)
        source = "\n".join(row[1] for row in rows)
        return [((text, source, min(row[2] for row in rows)), box, max(14, round(h * .10)))]

    def read(self, engine, image, ox, oy, span):
        import numpy as np
        pixels = np.ascontiguousarray(image[:, :, :3])
        if pixels.shape[1] > DET_SIDE:
            import cv2
            height = round(pixels.shape[0] * DET_SIDE / pixels.shape[1])
            pixels = cv2.resize(pixels, (DET_SIDE, height), interpolation=cv2.INTER_AREA)
        result, _ = engine(pixels, use_cls=False)
        # Filter before joining OCR lines so adjacent keys cannot form a dialogue prefix.
        lines = []
        height, width = pixels.shape[:2]
        for text, box in self.lines(result, ox, oy):
            cx = ((box[0] + box[2]) / 2 - ox) / width
            cy = ((box[1] + box[3]) / 2 - oy) / height
            if not (0.085 <= cx <= 0.915 and 0.10 <= cy <= 0.94):
                continue
            label = " ".join(text.casefold().split()).strip("[]")
            # Counters, prices, timers and keyboard icons are not dialogue.
            if not any(c.isalpha() for c in label) and label not in {"...", "…"}:
                continue
            if re.fullmatch(r"(?:\d+\s*[dhms]\s*)+|\d+\s*(?:ms|fps|xp)", label):
                continue
            if label in UI_LABELS or re.fullmatch(r"[a-z0-9]|f[0-9]{1,2}|[a-z]\s+[a-z]", label):
                continue
            if (label in HUD_ACTIONS or label == "go") and not (0.38 <= cx <= 0.62 and 0.23 <= cy <= 0.85):
                continue
            # Restore absolute screen coordinates after OCR downsampling.
            scaled = (ox + round((box[0]-ox)*image.shape[1]/width),
                      oy + round((box[1]-oy)*image.shape[0]/height),
                      ox + round((box[2]-ox)*image.shape[1]/width),
                      oy + round((box[3]-oy)*image.shape[0]/height))
            lines.append((text, scaled))
        if DEBUG:
            print(f"OCR {image.shape[1]}x{image.shape[0]}: {[t for t, _ in lines]}", flush=True)
        return self.panel(self.matcher.translate(lines, span, details=True), image, ox, oy)

    def ocr_loop(self):
        try:
            engine = self.load_engine()
            last_generation = missing_since = None
            visible = hidden = None
            confirm_return = False
            while not self.stopped.is_set():
                try:
                    generation, image, (ox, oy) = self.jobs.get(timeout=0.2)
                except queue.Empty:
                    continue
                if generation != self.generation:
                    continue
                if last_generation != generation:
                    last_generation = generation
                    missing_since = visible = hidden = None
                    confirm_return = False
                started = time.perf_counter()
                found = self.read(engine, image, ox, oy, (ox, ox + image.shape[1]))
                if self.stopped.is_set() or generation != self.generation:
                    continue
                now = time.monotonic()
                if found:
                    # A fading line can briefly be recognized again after it has gone.
                    source = found[0][0][1]
                    if hidden and source == hidden[0] and now - hidden[1] < REAPPEAR_GUARD:
                        if not confirm_return:
                            confirm_return = True
                            self.retry_ocr.set()
                            continue
                    missing_since = hidden = None
                    confirm_return = False
                    visible = source
                    self.emit(found)
                else:
                    confirm_return = False
                    if self.showing:
                        # Time the gap from the first failed read. A still frame may
                        # have gone several seconds without needing another OCR pass.
                        if missing_since is None:
                            missing_since = now
                        if now - missing_since >= MISS_GRACE:
                            hidden = (visible, now)
                            self.emit([])
                        else:
                            self.retry_ocr.set()
                # Leave CPU time for the game during continuously changing scenes.
                self.stopped.wait(min(0.08, (time.perf_counter() - started) * 0.4))
        except Exception as error:
            self.stopped.set()
            self.on_error(error)


class Bubbles:

    def __init__(self, root, family, colors=None):
        self.colors = bubble_style.palette(colors)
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
            target = len(text)
            if fraction >= 1 or (down and not self.pressed):
                count = len(text)
            elif advance and count < target:
                count = min(target, count + max(1, (target + 6) // 7))
            pending |= count < len(text)
            if count != self.progress.get(source, 0):
                self.progress[source] = count
                canvas.itemconfigure("translation", text=text[:count])
        self.pressed = down
        self.timer = self.root.after(4, self.animate) if pending else None


    def make(self):
        import tkinter as tk
        bg = KEY if sys.platform == "win32" else self.colors[0]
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

    def apply_colors(self, colors):
        self.colors = bubble_style.palette(colors)
        for (win, canvas), ((text, source, _), box, line_h) in zip(self.pool, self.shown):
            self.draw(win, canvas, text, box, line_h)
            canvas.itemconfigure("translation", text=text[:self.progress[source]])

    def draw(self, win, canvas, text, box, line_h):
        x1, y1, x2, y2, left, top, right, bottom = box
        limit_w, limit_h = x2-x1, y2-y1
        px, py = max(20, round(line_h*.85)), max(14, round(line_h*.55))
        layout = (box, text, line_h, self.colors)
        if getattr(canvas, "panel_layout", None) != layout:
            canvas.panel_layout = layout
            canvas.delete("all")
            size = int(line_h)
            label = canvas.create_text(px, py, anchor="nw", tags="translation",
                                       text=text, fill=bubble_style.foreground(self.colors),
                                       width=max(1, limit_w - 2*px), font=(self.family, -size, "bold"))
            while size > 10 and canvas.bbox(label)[3] + py > limit_h:
                size -= 1
                canvas.itemconfigure(label, font=(self.family, -size, "bold"))
            _, _, tx, ty = canvas.bbox(label)
            w = min(limit_w, max(tx + px, right-left + 2*px, 72))
            h = max(ty + py, bottom-top + 2*py, 48)
            x = max(x1, min(x2-w, (left+right-w)//2))
            y = max(y1, min(y2-h, (top+bottom-h)//2))
            canvas.configure(width=w, height=h)
            canvas.coords(label, max(px, (w-(tx-px))//2), max(py, (h-(ty-py))//2))
            bubble_style.paint(canvas, w, h, self.colors)
            win.geometry(f"{w}x{h}+{x}+{y}")
        if not self.hidden and not win.winfo_ismapped():
            win.deiconify()
            win.lift()

    def show(self, found):
        if found and self.shown and found[0][0][:2] == self.shown[0][0][:2]:
            old, new = self.shown[0][1], found[0][1]
            if len(new) == 8 and old[:4] == new[:4]:
                # Grow only when the game adds more words or wraps to another line.
                merged = (*old[:4], min(old[4], new[4]), min(old[5], new[5]),
                          max(old[6], new[6]), max(old[7], new[7]))
                found = [(found[0][0], merged, found[0][2])]
        if found == self.shown:
            return
        if found and len(found) == len(self.shown):
            if all(new[0][:2] == old[0][:2] and new[0][2] <= old[0][2]
                   and max(abs(a - b) for a, b in zip(new[1], old[1])) <= 6
                   for new, old in zip(found, self.shown)):
                return
        start = self.timer is None and found
        self.progress = {src: self.progress.get(src, 0) for (_, src, _), _, _ in found}
        self.shown = found
        while len(self.pool) < len(found):
            self.pool.append(self.make())
        for (win, canvas), ((text, src, fraction), box, line_h) in zip(self.pool, found):
            if fraction >= 1:
                self.progress[src] = len(text)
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
