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
ROI = (0.14, 0.65, 0.86, 1.0)  # gdzie zwykle jest tekst dialogu: ułamki okna gry (x1, y1, x2, y2)
CAPTURE_INTERVAL = 1 / 6
SLOW_INTERVAL = 0.32
MISS_GRACE = .16
REAPPEAR_GUARD = 1.5
RECHECK_INTERVAL = 1.5
DET_SIDE = 960
CHOICE_TOP = .16
CHOICE_END = .82
OCR_THREADS = 1
STILL = 4
MAX_JOIN = 4
PARTIAL_MIN = 5
LOOKAHEAD = 4
WRAP_EM = 24
READ_BASE = .8
READ_PER_CHAR = .055
READ_MIN = 1.8
READ_MAX = 6.0
SKIP_GUARD = .35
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
MENU_ACTIONS = {"reply", "answer", "retry", "try again", "try once more", "list",
                "send", "edit", "delete", "close", "select", "continue", "return to menu"}
MENU_KEYS = {key(label) for label in UI_LABELS | MENU_ACTIONS}
HUD_ACTIONS = {"enter", "exit", "jump", "dash", "walk", "grab", "inspect", "summon mount"}



class Matcher:
    def __init__(self, pairs, female=False, choices=()):
        compact = {"icouldsaythesametoyou": "Mogę powiedzieć to samo.",
                   "aliveandkickingasexpected": "Jak widać, w świetnej formie…",
                   "thesafedoorhadasecretcompartment": "W drzwiach sejfu była skrytka."}
        self.choices = {}
        for en, pl in choices:
            token = key(clean(en, female))
            if token and pl:
                self.choices[token] = compact.get(token, clean(pl, female))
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
        # A key icon such as "(E)" normalizes to the first initial of a name.
        if len(k) < 2 or not any(c.isalpha() for c in k):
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
        # A matched full utterance across rows beats predictions triggered
        # by a short last row such as "staying put".
        for _, n, i, text, k, partial in sorted(found, key=lambda f: (f[5], -f[0], -f[1])):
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
        self.choices = ()
        self.choice_seen = {}
        self.next_choice_scan = 0.0
        self.next_caption_scan = 0.0
        self.menu_visible = False
        self.showing = False
        self.game = GameWindow()
        self.capture = None
        self.portal = None
        self.black_since = None
        self.composite_worked = False
        self.capture_failures = 0
        self.generation = 0
        self.retry_ocr = threading.Event()

    def stop(self):
        self.stopped.set()

    @staticmethod
    def lines(result, ox=0, oy=0, keep_speaker=False):
        found = []
        for box, text, *_ in result or []:
            xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
            x1, x2 = min(xs), max(xs)
            speaker = SPEAKER.match(text)
            if not keep_speaker and speaker and len(text) > speaker.end():
                text = text[speaker.end():]
            found.append((round(min(ys) / 12), min(xs), text, (x1 + ox, min(ys) + oy, x2 + ox, max(ys) + oy)))
        return [(text, box) for _, _, text, box in sorted(found)]

    @staticmethod
    def thumb(image):
        import numpy as np
        h, w = image.shape[0] // 4 // 16 * 16, image.shape[1] // 4 // 16 * 16
        if not h or not w:
            return None
        # Sample the entire crop, including the bottom cinematic subtitle band.
        ys = np.arange(h) * image.shape[0] // h
        xs = np.arange(w) * image.shape[1] // w
        return image[ys[:, None], xs, :3].astype(np.int16).sum(axis=2) // 3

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

    def close_portal(self):
        if self.portal:
            self.portal.close()
            self.portal = None

    def grab(self, sct, rect):
        import numpy as np
        x, y, width, height = rect
        left, top, right, bottom = self.dialogue_bounds(width, height)
        if getattr(self.matcher, "choices", None):
            left, top, right = int(width * .06), int(height * CHOICE_TOP), width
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

        if not self.portal:
            try:
                if not self.capture:
                    self.capture = window_capture.Composite(self.game.window)
                frame = self.capture.grab(w, h, left, top)
                self.capture_failures = 0
                if frame[::4, ::4, :3].any():
                    self.black_since = None
                    self.composite_worked = True
                    return frame, origin
                # A cut to black is not a failure of the capture API.
                now = time.monotonic()
                if self.black_since is None:
                    self.black_since = now
                if self.composite_worked or now - self.black_since < 5:
                    return frame, origin
            except OSError as error:
                if DEBUG:
                    print(error, flush=True)
                self.close_capture()
                self.capture_failures += 1
                if self.capture_failures < 3:
                    return None
            self.close_capture()
            self.portal = window_capture.Portal(self.game.window, width, height, left, top)
        frame = self.portal.grab(self.stopped)
        if frame is None or self.game.poll() != rect or self.game.window != self.active_window:
            return None
        return frame, origin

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
                stack.callback(self.close_portal)
                sct = None
                if sys.platform == "win32":
                    import mss
                    sct = stack.enter_context(mss.mss())
                while not self.stopped.is_set():
                    if self.jobs.full():
                        self.stopped.wait(.05)
                        continue
                    rect = self.game.poll()
                    if DEBUG and rect != getattr(self, "_rect", 0):
                        self._rect = rect
                        print(f"OKNO GRY: {rect} (False = aktywne okno to nie gra, None = nieznane)", flush=True)
                    if rect is None:
                        # xdotool timed out. Preserve state across a brief stall.
                        self.stopped.wait(.25)
                        continue
                    if previous != rect or self.active_window != self.game.window:
                        self.generation += 1
                        previous = rect
                        self.active_window = self.game.window
                        self.close_capture()
                        self.black_since = None
                        self.capture_failures = 0
                        self.composite_worked = False
                        if self.portal:
                            if not rect:
                                self.portal.pause()
                            elif self.portal.window != self.game.window or self.portal.size != rect[2:]:
                                self.close_portal()
                        last_roi = None
                        self.choices = ()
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
                    interval = .18 if self.showing else RECHECK_INTERVAL
                    if self.changed(last_roi, roi) or self.retry_ocr.is_set() or now - last_read >= interval:
                        self.retry_ocr.clear()
                        last_read, last_roi = now, roi
                        try:
                            self.jobs.get_nowait()
                        except queue.Empty:
                            pass
                        self.jobs.put((self.generation, image, offset))
                    del image, result
                    self.stopped.wait(max(.01, CAPTURE_INTERVAL - (time.monotonic() - last_grab)))
        except Exception as error:
            self.stopped.set()
            self.on_error(error)

    def load_engine(self):
        import cv2
        from rapidocr_onnxruntime import RapidOCR
        cv2.setNumThreads(1)
        return RapidOCR(intra_op_num_threads=OCR_THREADS, inter_op_num_threads=1,
                        det_limit_side_len=DET_SIDE, det_limit_type="max")

    @staticmethod
    def dialogue_bounds(width, height):
        return tuple(int(f * size) for f, size in zip(ROI, (width, height, width, height)))

    @staticmethod
    def panel(found, image, ox, oy):
        if not found:
            return []
        h, w = image.shape[:2]
        # Matcher already joins wrapped OCR rows belonging to one utterance.
        # Independent hits must never be concatenated into a speech bubble.
        row, original, line_height = max(found, key=lambda hit: (hit[1][3], len(hit[0][1])))
        # Detector boxes include a halo around the letters. Use the mean
        # height of one OCR line, independent of wrapping and the menu crop.
        size = max(11, min(round(line_height * .68), round(w * .0165)))
        return [(row, (ox, oy, ox+w, oy+h, *original), size)]

    def read(self, engine, image, ox, oy, span):
        import numpy as np
        pixels = image
        if pixels.shape[1] > DET_SIDE:
            import cv2
            height = round(pixels.shape[0] * DET_SIDE / pixels.shape[1])
            pixels = cv2.resize(pixels, (DET_SIDE, height), interpolation=cv2.INTER_AREA)
        pixels = np.ascontiguousarray(pixels[:, :, :3])
        result, _ = engine(pixels, use_cls=False)
        panel = self.match_rows(self.lines(result, ox, oy, keep_speaker=True), pixels.shape, image, ox, oy, span)
        if panel or self.menu_visible:
            return panel
        # A small central crop gives short cinematic captions more pixels per
        # letter than the full-width detector. Bound extra work during gameplay.
        now = time.monotonic()
        if now < self.next_caption_scan:
            return []
        self.next_caption_scan = now + .48
        h, w = image.shape[:2]
        x, y = w // 4, int(h * .66)
        if w < 320 or h - y < 24:
            return []
        import cv2
        crop = image[y:, x:w-x, :3]
        scale = min(2, DET_SIDE / crop.shape[1])
        zoom = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        result, _ = engine(zoom, use_cls=False)
        rows = []
        for text, (l, t, r, b) in self.lines(result):
            if not .25 <= (l+r) / (2*zoom.shape[1]) <= .75:
                continue
            if key(text) not in self.matcher.exact:
                continue
            rows.append((text, (ox+x+l/scale, oy+y+t/scale, ox+x+r/scale, oy+y+b/scale)))
        return self.match_rows(rows, image.shape, image, ox, oy, span)

    @staticmethod
    def gold_label(image, box, ox, oy, width, height):
        """A gold speaker fragment can be recognized as a complete utterance."""
        if box[0]-ox >= width*.55 or box[2]-box[0] > width*.48:
            return False
        import numpy as np
        sx, sy = image.shape[1]/width, image.shape[0]/height
        x1, x2 = (max(0,round((x-ox)*sx)) for x in (box[0],box[2]))
        y1, y2 = (max(0,round((y-oy)*sy)) for y in (box[1],box[3]))
        region = image[y1:y2,x1:x2,:3]
        if not region.size:
            return False
        b,g,r = region.astype(np.int16).transpose(2,0,1)
        golden = (r>155) & (g>135) & (g-b>24) & (r-b>42)
        bright = (b>160) & (g>160) & (r>160) & (abs(r-b)<35)
        gold, white = np.count_nonzero(golden), np.count_nonzero(bright)
        if not (gold >= max(10, b.size*.016) and white < max(6, gold*.15)):
            return False
        gold_cols = np.flatnonzero(golden.sum(axis=0) >= 2)
        white_cols = np.flatnonzero(bright.sum(axis=0) >= 2)
        if not len(gold_cols):
            return True
        return not np.count_nonzero(white_cols > gold_cols[-1]+2) >= max(3, region.shape[0]*.3)

    @staticmethod
    def split_speaker(text, box, image, ox, oy, width, height):
        # The game renders the name in gold and speech in white. OCR can
        # put both in one box or report a separate label ending in a colon.
        prefix = SPEAKER.match(text) or re.match(
            r"^(?:[A-ZÀ-Ž?][\w’'?.-]*)(?: +[\w’'?.-]+){0,5} *[:：] *", text)
        # A role can be a separate OCR box, with the colon or pipe missing.
        if not prefix and box[0] - ox < width*.48:
            prefix = re.match(r"^(?:(?:[\w.-]+\s*)?[|│丨Il]?\s*Assistant|Front Carriage Voice)"
                              r"(?:\s*[:：;]\s*|\s+(?=[A-Z])|$)", text, re.I)
        if not prefix and key(text) == "frontcarriagevoice":
            return "", ox + round((box[2]-ox)*image.shape[1]/width) + 2
        if not prefix or box[0] - ox > width * .53:
            return text, None
        rest = text[prefix.end():].strip()
        sx, sy = image.shape[1]/width, image.shape[0]/height
        x = max(0, round((box[0]-ox)*sx))
        end = round((box[2]-ox)*sx)
        if not rest:
            return "", ox + end + 3
        # Estimate the split for monochrome captions, refine it using the
        # actual coloured pixels if the speaker and speech share a box.
        edge = x + round((end-x)*prefix.end()/len(text))
        top = max(0, round((box[1]-oy)*sy))
        bottom = round((box[3]-oy)*sy)
        region = image[top:bottom, x:end, :3]
        if region.size:
            import numpy as np
            b, g, r = region.astype(np.int16).transpose(2, 0, 1)
            gold = np.flatnonzero(((r > 145) & (g > 120) & (r-b > 42) & (g-b > 22)).sum(axis=0) >= 2)
            white = np.flatnonzero(((b > 155) & (g > 155) & (r > 155) & (abs(r-b) < 35)).sum(axis=0) >= 2)
            if len(gold) and len(white):
                first = white[white > gold[0]]
                if len(first) and abs(x + first[0] - edge) < (end-x)*.18:
                    edge = x + int(first[0]) - 1
        return rest, ox + edge

    @staticmethod
    def name_boundary(image, first, ox, oy):
        """Protect a gold name even when OCR returned only the white speech."""
        import numpy as np
        left, top, _, bottom = first
        x, y = left-ox, max(0, top-oy)
        height = bottom-top
        if not (height >= 8 and .10*image.shape[1] < x < .55*image.shape[1]):
            return None
        strip = image[y:bottom-oy, max(0, x-height*8):x, :3]
        if not strip.size:
            return None
        b, g, r = strip.astype(np.int16).transpose(2, 0, 1)
        gold = (r > 145) & (g > 120) & (r-b > 42) & (g-b > 22)
        cols = np.flatnonzero(gold.sum(axis=0) >= 2)
        if (len(cols) >= height*.35 and strip.shape[1]-cols[-1] <= height*2.2
                and gold.mean() < .36):
            return left
        return None

    @staticmethod
    def speech_start(image, first, edge, ox, oy):
        """Locate the gap after the gold colon in original screen pixels."""
        import numpy as np
        _, top, _, bottom = first
        h = bottom - top
        if h < 8 or bottom <= oy:
            return edge
        start = max(0, edge - ox - 8*h)
        strip = image[max(0, top-oy):bottom-oy, start:edge-ox+2*h, :3]
        if not strip.size:
            return edge
        b, g, r = strip.astype(np.int16).transpose(2, 0, 1)
        gold = np.flatnonzero(((r > 145) & (g > 120) & (r-b > 42) & (g-b > 22)).sum(axis=0) >= 2)
        white = np.flatnonzero(((b > 155) & (g > 155) & (r > 155) & (abs(r-b) < 35)).sum(axis=0) >= 2)
        if len(gold) < 3:
            return edge
        # Require more than one bright column. Leave a small margin
        # for the antialiased edge of the first letter, also on wrapped rows.
        after = white[white > gold[-1]]
        if len(after) < 2 or after[0] - gold[-1] > h:
            return edge
        return ox + start + max(int(gold[-1])+2, int(after[0])-max(3, h//5))

    def match_rows(self, rows, shape, image, ox, oy, span):
        # Filter before joining OCR lines so adjacent keys cannot form a dialogue prefix.
        lines = []
        height, width = shape[:2]
        # Inspect the entire crop before discarding controls near its edges.
        labels = {key(text) for text, _ in rows}
        self.menu_visible = ({"cancel", "confirm"} <= labels or "cancelconfirm" in labels
                             or bool(labels & {"retry", "tryagain", "tryoncemore", "returntomenu"}))
        if self.menu_visible:
            self.matcher.cursor = -1
            return []
        # Never let a button shared with the speech dictionary (e.g. "A magic
        # box." / "A magic box?") enter speech matching between choice scans.
        choices = getattr(self.matcher, "choices", {})
        # Choice buttons start to the right of centre, above the spoken line.
        # Detect them before filtering text, even if a button has no translation.
        choice_bottom = max((box[3] - oy for text, box in rows
                             if width * .60 <= box[0] - ox <= width * .84
                             and ((box[1] - oy) < height * .57 or key(text) in choices)
                             and key(text) not in MENU_KEYS and text.casefold() not in HUD_ACTIONS
                             and len(key(text)) >= 3 and any(c.isalpha() for c in text)),
                            default=0)
        speaker_edge = None
        for text, box in rows:
            if (box[0]-ox >= width*.55 and key(text) in choices):
                continue
            if choice_bottom and (box[1] + box[3]) / 2 - oy <= choice_bottom:
                continue
            if self.gold_label(image, box, ox, oy, width, height):
                edge = ox + round((box[2]-ox)*image.shape[1]/width) + 2
                speaker_edge = max(edge, speaker_edge or edge)
                continue
            text, edge = self.split_speaker(text, box, image, ox, oy, width, height)
            if edge is not None:
                speaker_edge = max(edge, speaker_edge or edge)
                if not text:
                    continue
                box = (ox + (edge-ox)*width/image.shape[1], *box[1:])
            cx = ((box[0] + box[2]) / 2 - ox) / width
            cy = ((box[1] + box[3]) / 2 - oy) / height
            if not (0.085 <= cx <= 0.915 and 0.10 <= cy <= 0.94):
                continue
            # The extra strip below the normal HUD is for centred cutscenes.
            if speaker_edge is None and cy > .78 and not .28 <= cx <= .72:
                continue
            label = " ".join(text.casefold().split()).strip("[]")
            # Counters, prices, timers and keyboard icons are not dialogue.
            if not any(c.isalpha() for c in label) and label not in {"...", "…"}:
                continue
            if re.fullmatch(r"(?:\d+\s*[dhms]\s*)+|\d+\s*(?:ms|fps|xp)", label):
                continue
            token = key(text)
            # Ignore short HP-area fragments before combining adjacent OCR boxes.
            if cx >= 0.75 and cy >= 0.55 and len(token) <= 6:
                continue
            if token in MENU_KEYS or re.fullmatch(r"[a-z0-9]|f[0-9]{1,2}", token) or re.fullmatch(r"[a-z]\s+[a-z]", label):
                continue
            # A bare name or action can match a punctuated line or predict
            # an entire sentence. Keep spoken calls such as "Ashley!".
            words = text.strip().split()
            if label in HUD_ACTIONS or label == "go":
                continue
            # A final period is often lost on small centred captions. Only
            # allow a complete index hit here, never a one-word prediction.
            caption = .76 <= cy <= .94 and .38 <= cx <= .62 and token in self.matcher.exact
            if (not caption and len(words) <= 4 and text.strip()[-1].isalnum()
                    and (len(words) == 1 or all(w[0].isupper() for w in words))):
                continue
            # Restore absolute screen coordinates after OCR downsampling.
            scaled = (ox + round((box[0]-ox)*image.shape[1]/width),
                      oy + round((box[1]-oy)*image.shape[0]/height),
                      ox + round((box[2]-ox)*image.shape[1]/width),
                      oy + round((box[3]-oy)*image.shape[0]/height))
            lines.append((text, scaled))
        if DEBUG:
            print(f"OCR {image.shape[1]}x{image.shape[0]}: {[t for t, _ in lines]}", flush=True)
        if choice_bottom:
            # Leave room for the button frame. Clear stale bubbles immediately
            # when a choice appears without a line of speech below it.
            offset = round((choice_bottom / height + .07) * image.shape[0])
            image = image[offset:]
            oy += offset
            if image.shape[0] < 48 or not lines:
                self.menu_visible = True
                return []
        if speaker_edge is None and lines:
            speaker_edge = self.name_boundary(image, lines[0][1], ox, oy)
        if speaker_edge is not None and speaker_edge < ox + image.shape[1] - 72:
            if lines:
                speaker_edge = self.speech_start(image, lines[0][1], speaker_edge, ox, oy)
            # Make the speaker boundary the actual left limit of the window.
            image = image[:, speaker_edge-ox:]
            ox = speaker_edge
        if speaker_edge is not None:
            # E.g. OCR split "Ashley | Assistant:" into "Ashley." and
            # "Assistant:". Neither fragment belongs to the speech index.
            lines = [(text, box) for text, box in lines if box[2] > speaker_edge]
        hits = self.matcher.translate(lines, span, details=True)
        # Reject button matches after prediction/fuzzy matching too. A short
        # label may be an exact line in a different chapter or OCR may drop
        # a letter, so checking the raw string alone is not sufficient.
        hits = [hit for hit in hits if not (
            (hit[0][1] in choices or any(hit[0][0] == item[0] for item in self.choices))
            and hit[1][0] >= span[0] + .55 * (span[1]-span[0]))]
        if speaker_edge is not None and lines:
            # Do not let a predicted suffix on the second line replace the
            # speaker's full utterance when the first row is still unreadable.
            hits = [hit for hit in hits if hit[0][2] >= 1 or hit[1][1] <= lines[0][1][1]+hit[2]*.5]
        panel = self.panel(hits, image, ox, oy)
        if panel and speaker_edge == ox:
            row, box, size = panel[0]
            panel = [(row, (*box[:4], ox, *box[5:]), size)]
        if choice_bottom and not panel:
            self.menu_visible = True
        return panel

    def scan_choices(self, engine, image, ox, oy, now):
        import numpy as np
        from rapidfuzz import process, fuzz
        h, w = image.shape[:2]
        # This crop covers just the right answer column, starting above
        # the first of five rows. It is independent of the subtitle crop.
        left = int(w * .58)
        bottom = round(h * (CHOICE_END-CHOICE_TOP)/(1-CHOICE_TOP))
        pixels = image[:bottom, left:int(w*.96)]
        scale = max(.72, max(pixels.shape[:2]) / DET_SIDE)
        if scale != 1:
            import cv2
            pixels = cv2.resize(pixels, None, fx=1/scale, fy=1/scale, interpolation=cv2.INTER_AREA if scale>1 else cv2.INTER_CUBIC)
        result, _ = engine(np.ascontiguousarray(pixels[:, :, :3]), use_cls=False)
        index = self.matcher.choices
        detected = {}
        rows = []
        for text, (l, t, r, b) in self.lines(result):
            x1, x2 = ox + left + l*scale, ox + left + r*scale
            y1, y2 = oy + t*scale, oy + b*scale
            if ox+w*.58 <= x1 <= ox+w*.86 and y2 > y1 and len(key(text)) > 1:
                rows.append((text, x1, y1, x2, y2))
        used = set()
        for i, (text, x1, y1, x2, y2) in enumerate(rows):
            if i in used:
                continue
            line_h = y2-y1
            token = key(text)
            # Join wrapped labels only inside one button. Adjacent buttons
            # have a much larger gap than two baselines of the same label.
            if i+1 < len(rows):
                tail, l, t, r, b = rows[i+1]
                if abs(l-x1) <= line_h and 0 < t-y1 < 1.85*line_h:
                    joined = key(text+" "+tail)
                    if joined not in index and len(joined) >= 12:
                        hit = process.extractOne(joined, index.keys(), scorer=fuzz.ratio, score_cutoff=92)
                        if hit:
                            joined = hit[0]
                    if joined in index:
                        token, x2, y2 = joined, max(x2,r), b
                        used.add(i+1)
            # The choice icon sometimes becomes a single extra OCR character.
            if token not in index and len(token) >= 6 and token[1:] in index:
                token = token[1:]
            if token not in index and len(token) >= 8:
                match = process.extractOne(token, index.keys(), scorer=fuzz.ratio, score_cutoff=91)
                if match:
                    token = match[0]
            if token not in index:
                continue
            mid = round((y1+y2)/2)
            start = round(x2 + max(8, line_h*.65))
            room = ox + w - start - round(w*.012)
            if room < 48:
                continue
            item = (index[token], start, mid, room, max(10, min(round(h*.021), round(line_h*.82))))
            old = self.choice_seen.get(token)
            if old and abs(old[1][2]-mid) < (y2-y1)*.7:
                item = old[1]
            detected[token] = (now, item)
        # Keep a highlighted row through transient misses. A different option
        # at the same height replaces it immediately.
        # A two-button list often loses just the highlighted row. One shared
        # row at its previous position is enough while the other is obscured.
        same_list = any(abs(item[2] - self.choice_seen[k][1][2]) <= item[4]
                        for k, (_, item) in detected.items() if k in self.choice_seen)
        for token, (seen, item) in self.choice_seen.items():
            if token in detected or (not same_list and now-seen > .85):
                continue
            if not any(abs(other[2]-item[2]) < item[4] for _, other in detected.values()):
                detected[token] = (now if same_list else seen, item)
        self.choice_seen = detected
        return tuple(sorted((v[1] for v in detected.values()), key=lambda item: item[2]))

    def read_frame(self, engine, image, ox, oy, generation):
        h, w = image.shape[:2]
        if not getattr(self.matcher, "choices", None):
            return self.read(engine, image, ox, oy, (ox, ox+w))
        now = time.monotonic()
        if now >= self.next_choice_scan:
            self.next_choice_scan = now + (.32 if self.choices else .52)
            options = self.scan_choices(engine, image, ox, oy, now)
            if generation != self.generation:
                return []
            self.choices = options
        # Restore the original dialogue crop, below the last choice.
        top = round(h * (.65-CHOICE_TOP)/(1-CHOICE_TOP))
        right = round(w * .88 / .94)
        if self.choices:
            # Leave half a button of clearance even when OCR only saw one
            # of the two text rows. Keep a minimum dialogue band at the bottom.
            top = max(top, max(mid + round(size*1.95) - oy for _, _, mid, _, size in self.choices))
        if h - top < 48:
            return []
        return self.read(engine, image[top:, :right], ox, oy+top, (ox, ox+right))

    @staticmethod
    def glyphs(image, box, ox, oy):
        """Sparse reference of bright lettering, independent of the moving scene."""
        if len(box) != 8:
            return None
        import numpy as np
        left, top, right, bottom = box[4:]
        x, y = max(0, left-ox), max(0, top-oy)
        area = image[y:bottom-oy:2, x:right-ox:2, :3]
        if not area.size:
            return None
        white = (area[:,:,0] > 170) & (area[:,:,1] > 170) & (area[:,:,2] > 170)
        count = np.count_nonzero(white)
        if count < 10 or count > white.size * .5:
            return None
        rows, cols = np.nonzero(white)
        step = max(1, count // 500)
        # Sample nearby dark pixels as well: a bright scene transition must
        # not be mistaken for the old lettering.
        dark_y, dark_x = np.nonzero(area.max(axis=2) < 120)
        stride = max(1, len(dark_y)//500)
        return (y + rows[::step]*2, x + cols[::step]*2,
                y + dark_y[::stride]*2, x + dark_x[::stride]*2)

    @staticmethod
    def still_visible(image, points):
        if points is None:
            return False
        import numpy as np
        y, x, dy, dx = points
        if y.max() >= image.shape[0] or x.max() >= image.shape[1]:
            return False
        if len(dy) and (dy.max() >= image.shape[0] or dx.max() >= image.shape[1]):
            return False
        light = np.mean(np.min(image[y,x,:3], axis=1) > 145)
        background = np.mean(np.min(image[dy,dx,:3], axis=1) > 145) if len(dy) else 0
        return light >= .68 and light - background >= .42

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
                    points = None
                    last_check = 0.0
                    self.choice_seen.clear()
                    self.next_choice_scan = 0.0
                    missing_since = visible = hidden = None
                    confirm_return = False
                started = time.perf_counter()
                # Avoid re-running the models on an unchanged, fully read line.
                # Periodically check for new options and additional words.
                if (self.showing and points is not None and not self.choices
                        and started - last_check < .23 and self.still_visible(image, points)):
                    continue
                # Discard vanished lettering before waiting for the next OCR pass.
                if self.showing and points is not None and not self.still_visible(image, points):
                    hidden = (visible, time.monotonic())
                    visible = points = missing_since = None
                    confirm_return = False
                    self.emit([])
                    self.retry_ocr.set()
                last_check = started
                found = self.read_frame(engine, image, ox, oy, generation)
                if self.stopped.is_set() or generation != self.generation:
                    continue
                now = time.monotonic()
                if self.menu_visible:
                    # A menu is a scene change, not a transient OCR miss.
                    missing_since = visible = hidden = None
                    confirm_return = False
                    if self.showing:
                        self.emit([])
                elif found:
                    # A fading line can briefly be recognized again after it has gone.
                    source = found[0][0][1]
                    if (self.showing and visible and source != visible and
                            found[0][0][2] < 1 and source in visible and
                            self.still_visible(image, points)):
                        # A confirmed next line wins even if shorter. Only
                        # suppress tentative fragments of the same utterance.
                        missing_since = None
                        continue
                    if hidden and source == hidden[0] and now - hidden[1] < REAPPEAR_GUARD:
                        if not confirm_return:
                            confirm_return = True
                            self.retry_ocr.set()
                            continue
                    missing_since = hidden = None
                    confirm_return = False
                    if visible != source or points is None or found[0][0][2] >= 1:
                        points = self.glyphs(image, found[0][1], ox, oy)
                    if found[0][0][2] < 1:
                        last_check = 0.0
                    visible = source
                    self.emit(found)
                else:
                    confirm_return = False
                    if self.showing:
                        # Time the gap from the first failed read. A still frame may
                        # have gone several seconds without needing another OCR pass.
                        if self.still_visible(image, points):
                            missing_since = None
                            continue
                        if missing_since is None:
                            missing_since = now - (time.perf_counter() - started)
                        # End promptly if we have visual evidence that the line
                        # vanished. Without it, tolerate a longer OCR gap.
                        grace = .22 if points is not None else MISS_GRACE
                        if now - missing_since >= grace:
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
        self.choice_pool, self.choices = [], ()
        self.choice_sources = frozenset()
        self.excluded = sys.platform == "win32"
        self.hidden = self.pressed = False
        self.progress = {}
        self.timer = None
        self.reveals = {}
        self.previous_line = ""
        self.anchor = None
        self.last_bounds = None
        self.linger = None
        self.clicked = False
        self.skipped = None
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

    @staticmethod
    def word_schedule(text, source):
        # The OCR index stores normalized English, without spaces/punctuation.
        # Compare like lengths. Finish long lines early enough to read them.
        ends = [m.end() for m in re.finditer(r"\S+", text)] or [len(text)]
        ends[-1] = len(text)
        ratio = min(1.0, len(key(source)) / max(1, len(key(text))))
        interval = min(.115 * max(.35, ratio), 1.65 / max(1, len(ends)-1))
        return ends, interval

    def animate(self):
        self.timer = None
        if not self.shown:
            return
        down = self.left_down()
        now = time.monotonic()
        pending = False
        for (_, canvas), ((text, source, _), _, _) in zip(self.pool, self.shown):
            start, ends, interval = self.reveals[source]
            index = min(len(ends)-1, int((now-start) / interval))
            count = len(text) if down and not self.pressed else ends[index]
            count = max(count, self.progress[source])
            pending |= count < len(text)
            if count != self.progress[source]:
                self.progress[source] = count
                canvas.itemconfigure("translation", text=self.previous_line + text[:count])
        self.pressed = down
        if pending:
            self.timer = self.root.after(16, self.animate)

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
            self.draw(win, canvas, self.previous_line + text, box, line_h)
            canvas.itemconfigure("translation", text=self.previous_line + text[:self.progress[source]])

    def draw(self, win, canvas, text, box, line_h):
        x1, y1, x2, y2, left, top, right, bottom = box
        area_x, area_y = x1, y1
        if getattr(self, "anchor", None):
            x1, y1 = self.anchor
        limit_w, limit_h = x2-x1, y2-y1
        px, py = max(7, round(line_h*.45)), max(4, round(line_h*.25))
        layout = (box, text, line_h, self.colors, getattr(self, "anchor", None))
        if getattr(canvas, "panel_layout", None) != layout:
            canvas.panel_layout = layout
            canvas.delete("all")
            size = int(line_h)
            cover_w = right-left + 4
            wrap = min(limit_w, max(cover_w, round(line_h*WRAP_EM)))
            label = canvas.create_text(px, py, anchor="nw", tags="translation",
                                       text=text, fill=bubble_style.foreground(self.colors),
                                       width=max(1, wrap - 2*px), font=(self.family, -size))
            if wrap < limit_w and canvas.bbox(label)[3] + py > limit_h:
                canvas.itemconfigure(label, width=max(1, limit_w - 2*px))
            while size > 10 and canvas.bbox(label)[3] + py > limit_h:
                size -= 1
                canvas.itemconfigure(label, font=(self.family, -size))
            _, _, tx, ty = canvas.bbox(label)
            w = min(limit_w, max(tx + px, cover_w, 42))
            h = min(limit_h, max(ty + py, bottom-top + 4, 26))
            x = max(x1, min(x2-w, (left+right-w)//2, left-2))
            y = max(y1, min(y2-h, (top+bottom-h)//2))
            # A correction of the recognized text may require more space,
            # but must never recenter the window or the first word.
            if getattr(self, "anchor", None):
                x = min(self.anchor[0], max(area_x, left-2))
                y = min(self.anchor[1], max(area_y, top-2))
                w = min(max(w, self.last_bounds[2], right-x+4), x2-x)
                h = min(max(h, self.last_bounds[3], bottom-y+4), y2-y)
            self.last_bounds = (x, y, w, h)
            canvas.configure(width=w, height=h)
            canvas.coords(label, px, py + max(0, (h - ty - py) // 2))
            bubble_style.paint(canvas, w, h, self.colors)
            win.geometry(f"{w}x{h}+{x}+{y}")
        if not self.hidden and not win.winfo_ismapped():
            win.deiconify()
            win.lift()

    def carry_over(self, found):
        """Keep at most one short-lived spoken line, never the displayed history."""
        if not self.shown or not found:
            return ""
        old, src, fraction = self.shown[0][0]
        text, next_src, _ = found[0][0]
        if src == next_src:
            return self.previous_line
        duration = time.monotonic() - self.reveals[src][0]
        # Carry only brief interjections, never a full previous paragraph.
        if len(old) > 55 or len(old.split()) > 9:
            return ""
        reading_time = .5
        if (duration >= reading_time or key(text).startswith(key(old))
                or next_src.startswith(src) or src.startswith(next_src)
                or (src in self.choice_sources and self.choices)
                or any(old == option[0] for option in self.choices)
                or (fraction < 1 and (duration < .35 or src[:5] == next_src[:5]))):
            return ""
        return old + "\n"

    def clear_history(self, history, source):
        if self.shown and self.previous_line == history and self.shown[0][0][1] == source:
            self.previous_line = ""
            text = self.shown[0][0][0]
            self.pool[0][1].itemconfigure("translation", text=text[:self.progress[source]])

    def reading_deadline(self):
        (text, source, _), _, _ = self.shown[0]
        start, ends, interval = self.reveals[source]
        words = len(self.previous_line + text)
        reading = min(READ_MAX, max(READ_MIN, READ_BASE + READ_PER_CHAR*words))
        return start + interval*(len(ends)-1) + reading

    def expire(self):
        self.linger = None
        self.show([])

    def poll_click(self):
        down = self.left_down()
        clicked = down and not self.clicked
        self.clicked = down
        if not clicked or not self.shown:
            return False
        self.skipped = (self.shown[0][0][1], time.monotonic())
        self.show([])
        return True

    def show(self, found, linger=False):
        if self.linger is not None:
            if not found and linger and self.shown:
                return
            self.root.after_cancel(self.linger)
            self.linger = None
        if found and self.skipped and found[0][0][1] == self.skipped[0]:
            if time.monotonic() - self.skipped[1] < SKIP_GUARD:
                return
        elif found:
            self.skipped = None
        if not found and linger and self.shown and self.reveals:
            wait = self.reading_deadline() - time.monotonic()
            if wait > .05:
                for (_, canvas), ((text, source, _), _, _) in zip(self.pool, self.shown):
                    self.progress[source] = len(text)
                    canvas.itemconfigure("translation", text=self.previous_line + text)
                if self.timer is not None:
                    self.root.after_cancel(self.timer)
                    self.timer = None
                self.linger = self.root.after(round(wait*1000), self.expire)
                return
        # A late OCR result from before the menu opened must never replace
        # the speech with a choice or carry it into the next utterance.
        if found and self.choices:
            row, bounds, _ = found[0]
            if any(row[0] == item[0] for item in self.choices):
                return
            if len(bounds) == 8:
                floor = max(mid + round(size*1.95) for _, _, mid, _, size in self.choices)
                if bounds[7] <= floor and row[1] in self.choice_sources:
                    return
                if bounds[1] < floor < bounds[3]-26:
                    found = [(row, (bounds[0], floor, *bounds[2:]), found[0][2])]
        if not found:
            self.anchor = self.last_bounds = None
        if found and self.shown and found[0][0][:2] == self.shown[0][0][:2]:
            old, new = self.shown[0][1], found[0][1]
            # Left/top of the crop change with the measured name and choice
            # rows. Its bottom right stays fixed until the game window moves.
            if len(new) == len(old) == 8 and old[2:4] == new[2:4]:
                # Grow when the game reveals more of the English line, so
                # none of it shows around the window. Preserve the word timer.
                if self.last_bounds:
                    x, y, w, h = self.last_bounds
                    l, t = min(old[4], new[4]), min(old[5], new[5])
                    r, b = max(old[6], new[6]), max(old[7], new[7])
                    if not (l+1 >= x and t+1 >= y and r <= x+w-1 and b <= y+h-1):
                        row, _, size = self.shown[0]
                        box = (*old[:4], l, t, r, b)
                        self.shown = [(row, box, size)]
                        self.anchor = self.last_bounds[:2]
                        win, canvas = self.pool[0]
                        text, src, _ = row
                        self.draw(win, canvas, self.previous_line + text, box, size)
                        canvas.itemconfigure("translation", text=self.previous_line + text[:self.progress[src]])
                return
        elif found and found[0][0][2] < 1 and len(found[0][1]) == 8:
            row, box, line_h = found[0]
            x1, y1, x2, y2, left, top, right, bottom = box
            # Reserve space for the full source from the first partial read.
            # Mirror the start of the line around the game's dialogue centre.
            full = round((right - left) / max(row[2], 0.01))
            if left - x1 <= 3*line_h:
                width = min(x2 - left, max(right - left, full))
                start_x = left
            else:
                width = min(x2 - x1, max(abs(x1 + x2 - 2*left), full))
                start_x = min(left, (x1 + x2 - width) // 2)
            if left - x1 <= 3*line_h and full > x2-left:
                bottom = min(y2, bottom + max(line_h, bottom-top))
            box = (x1, y1, x2, y2, start_x, top, start_x + width, bottom)
            found = [(row, box, line_h)]
        if found == self.shown:
            return
        if found and len(found) == len(self.shown):
            if all(new[0][:2] == old[0][:2] and new[0][2] <= old[0][2]
                   and max(abs(a - b) for a, b in zip(new[1], old[1])) <= 6
                   for new, old in zip(found, self.shown)):
                return
        keep_anchor = False
        if self.last_bounds and self.shown and found:
            old_row, old_box, old_h = self.shown[0]
            row, new_box, new_h = found[0]
            if len(old_box) == len(new_box) == 8 and old_box[2:4] == new_box[2:4]:
                old_src, new_src = old_row[1], row[1]
                same_start = old_src.startswith(new_src) or new_src.startswith(old_src)
                same_line = abs(old_box[5]-new_box[5]) <= max(old_h, new_h)
                if same_line and row[2] < 1 and old_src.startswith(new_src) and len(old_src) > len(new_src) >= 5:
                    # A dropped suffix is not a new line. Avoid restarting the
                    # typewriter on a shorter match from the same words.
                    return
                # A new prediction on the same baseline may belong to a
                # different speaker. Only pin matching dialogue prefixes.
                keep_anchor = same_start
        self.previous_line = self.carry_over(found)
        if self.previous_line:
            old_source = self.shown[0][0][1]
            remaining = self.reveals[old_source][0] + .5 - time.monotonic()
            self.root.after(max(1, round(remaining*1000)), self.clear_history, self.previous_line, found[0][0][1])
        self.anchor = self.last_bounds[:2] if keep_anchor and not self.previous_line else None
        # Geometry may change when choices appear. OCR completeness must
        # neither restart nor fast-forward the independent word timer.
        previous = {src: text for (text, src, _), _, _ in self.shown}
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        reveals, progress = {}, {}
        self.shown = found
        while len(self.pool) < len(found):
            self.pool.append(self.make())
        for (win, canvas), ((text, src, _), box, line_h) in zip(self.pool, found):
            self.draw(win, canvas, self.previous_line + text, box, line_h)
            if previous.get(src) == text:
                reveals[src] = self.reveals[src]
                progress[src] = self.progress[src]
            else:
                ends, interval = self.word_schedule(text, src)
                reveals[src] = (time.monotonic(), ends, interval)
                progress[src] = len(text) if self.skipped and self.skipped[0] == src else ends[0]
            canvas.itemconfigure("translation", text=self.previous_line + text[:progress[src]])
        self.reveals, self.progress = reveals, progress
        for win, _ in self.pool[len(found):]:
            win.withdraw()
        if found:
            self.pressed = self.left_down()
            self.animate()

    def show_choices(self, choices):
        if choices == self.choices:
            return
        self.choices = choices
        if choices and self.shown:
            text, src, _ = self.shown[0][0]
            if any(text == item[0] for item in choices):
                self.show([])
            elif self.previous_line and any(self.previous_line.strip() == item[0] for item in choices):
                self.previous_line = ""
                self.apply_colors(self.colors)
        while len(self.choice_pool) < len(choices):
            self.choice_pool.append(self.make())
        for (win, canvas), (text, x, mid, room, size) in zip(self.choice_pool, choices):
            canvas.delete("all")
            canvas.configure(bg="#17171d")
            label = canvas.create_text(5, 2, anchor="nw", text=" ".join(text.split()),
                                       fill="#fffbed", font=(self.family, -size))
            while size > 1 and canvas.bbox(label)[2]+5 > room:
                size -= 1
                canvas.itemconfigure(label, font=(self.family, -size))
            _, _, right, bottom = canvas.bbox(label)
            w, h = min(room, right+5), bottom+2
            canvas.configure(width=w, height=h)
            win.geometry(f"{w}x{h}+{x}+{mid-h//2}")
            if not self.hidden:
                win.deiconify()
                win.lift()
        for win, _ in self.choice_pool[len(choices):]:
            win.withdraw()

    def hide(self):
        self.show_choices(())
        self.show([])

    def blank(self, hidden):
        self.hidden = hidden
        for win, _ in self.pool[:len(self.shown)] + self.choice_pool[:len(self.choices)]:
            if hidden:
                win.withdraw()
            else:
                win.deiconify()
                win.lift()
