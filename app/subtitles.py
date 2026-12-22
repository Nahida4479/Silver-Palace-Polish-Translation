import os
import queue
import re
import sys
import threading
import time
from bisect import bisect_left
from itertools import combinations
from contextlib import ExitStack
from typing import NamedTuple

from app import bubble_style
from common.dialogue import SPEAKER, clean, key
from app import game_process, window_capture

DEBUG = bool(os.environ.get("SPOLSZCZENIE_DEBUG"))
ROI = (0.14, 0.65, 0.86, 1.0)  # gdzie zwykle jest tekst dialogu: ułamki okna gry (x1, y1, x2, y2)
CAPTURE_INTERVAL = .1
IDLE_INTERVAL = .2
FULL_INTERVAL = .25
SETTLED_RECHECK = .8
VANISH_FRAMES = 2
TEXT_LEVEL = 200
SLOW_INTERVAL = 0.32
MISS_GRACE = .16
REAPPEAR_GUARD = 1.5
UNCONFIRMED_READS, UNCONFIRMED_LIMIT = 3, 2.4
RECHECK_INTERVAL = 1.5
DET_SIDE = 960
CHOICE_TOP = .16
CHOICE_END = .82
OCR_THREADS = 1
STILL = 4
MAX_JOIN = 4
PARTIAL_MIN = 5
LOOKAHEAD = 4
FUZZY_PREFIX = 12
TRUNCATED = (12, 16, 24, 32, 40)
WRAP_EM = 24
LETTER_EM = .36
RED = "#240e1e"
KEY = "#010203"
MISSING = "\0"
HIDE_NOW = ("hide now",)
READ_BASE, READ_PER_CHAR, READ_MIN, READ_MAX = .8, 1 / 17, 1.5, 4.0
PLAYER, SIBLING = "\1", "\2"
NAMES = re.compile(r"[{<](Second)?PlayerName[}>]")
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



class Speech(NamedTuple):
    text: str
    source: str
    fraction: float
    center: int
    height: int
    ink_height: int


class Matcher:
    def __init__(self, pairs, female=False, choices=(), ids=None):
        compact = {"icouldsaythesametoyou": "Mogę powiedzieć to samo.",
                   "aliveandkickingasexpected": "Jak widać, w świetnej formie…",
                   "thesafedoorhadasecretcompartment": "W drzwiach sejfu była skrytka."}
        self.choices = {}
        for en, pl in choices:
            token = key(clean(en, female))
            if token and pl and any(c.isalpha() for c in clean(pl, female)):
                self.choices[token] = compact.get(token, clean(pl, female))
        cleaned = [(clean(en, female), None if pl and "{" in pl and not any(
            c.isalpha() for c in clean(pl, female)) else pl) for en, pl in pairs]
        self.names = {PLAYER: "…", SIBLING: "Hugin" if female else "Munin"}
        self.exact = {}
        for source, pl in sorted(cleaned, key=lambda pair: (pair[1] is None, "{" in pair[0])):
            k = key(source)
            if k:
                if pl is not None:
                    pl = NAMES.sub(lambda m: SIBLING if m.group(1) else PLAYER, pl)
                self.exact.setdefault(k, clean(pl, female) if pl is not None else MISSING + source)
        self.length = {}
        for source, _ in cleaned:
            self.length.setdefault(key(source), len(" ".join(source.split())))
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
        self.truncated = {}
        self.prefixes = sorted(self.exact)
        self.starts = [k[:FUZZY_PREFIX] for k in self.prefixes]
        self.translated = sum(not v.startswith(MISSING) for v in self.exact.values())
        self.cursor = -1
        self.following, self.scene = self.script(cleaned, ids)

    def script(self, cleaned, ids):
        """The line that comes next in the same scene, for lines whose next line is certain."""
        if not ids or len(ids) != len(cleaned):
            return {}, {}
        place, scene = [], {}
        for (source, pl), ident in zip(cleaned, ids):
            table, _, number = ident.partition(":")
            k = key(source)
            ok = k in self.exact and not self.exact[k].startswith(MISSING) and number.isdigit() and len(number) > 3
            place.append((k, table, number[:-3], int(number[-3:]) if ok else None))
            if ok:
                scene.setdefault(k, set()).add((table, number[:-3]))
        following = {}
        for (k, table, group, n), (nk, ntable, ngroup, nn) in zip(place, place[1:]):
            if n is None or nn is None or n >= 800 or nn != n + 1 or (table, group) != (ntable, ngroup):
                continue
            following.setdefault(k, set()).add(nk)
        following = {k: next(iter(v)) for k, v in following.items()
                     if len(v) == 1 and len(scene[k]) == 1 and v != {k}}
        return following, {k: next(iter(v)) for k, v in scene.items() if len(v) == 1}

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

    def named(self, text):
        for mark, name in self.names.items():
            text = text.replace(mark, name)
        return text

    def unnamed(self, text):
        """The OCR index has no player names. Try the line without them."""
        words = text.split()
        if not 2 <= len(words) <= 60:
            return []
        keys = [key(word) for word in words]
        names = [i for i, word in enumerate(words)
                 if any(c.isdigit() for c in keys[i]) or word.strip("\"'“”‘’(…[.,!?:;-")[:1].isupper()]
        found, seen = [], set()
        for count in (1, 2):
            for picked in combinations(names, count):
                k = "".join(part for i, part in enumerate(keys) if i not in picked)
                if len(k) >= 10 and k not in seen:
                    seen.add(k)
                    found.append((k, picked))
        return found

    def following_line(self, k):
        """The scene's next line, when it continues past what is typed so far."""
        if self.cursor < 0 or self.pos.get(k) == self.cursor or self.cursor + 1 >= len(self.order):
            return None
        nxt = self.order[self.cursor + 1]
        return nxt if len(nxt) > len(k) and nxt.startswith(k) else None

    def noisy_prefix(self, k):
        """One OCR error is allowed only if exactly one line still fits."""
        from rapidfuzz import fuzz, process
        from rapidfuzz.distance import Levenshtein
        # An insertion or deletion also shifts the last letter out of the slice.
        n = len(k)
        match = None
        cutoff = int(100 - 100 / FUZZY_PREFIX)
        for _, _, i in process.extract_iter(k[:FUZZY_PREFIX], self.starts, scorer=fuzz.ratio,
                                            score_cutoff=cutoff):
            cand = self.prefixes[i]
            if len(cand) <= n or not any(
                    Levenshtein.distance(k, cand[:end], score_cutoff=1) <= 1
                    for end in (n, n-1, n+1)):
                continue
            if match is not None:
                return None
            match = cand
        return match

    def find(self, text, early=False, spoken=False):
        k = key(text)
        if k in self.exact:
            longer = self.following_line(k) if early else None
            if longer:
                return self.named(self.exact[longer]), 100, longer, True
            return self.named(self.exact[k]), 101, k, False
        if spoken and self.cursor >= 0 and len(k) >= 3:
            nxt = self.following.get(self.order[self.cursor])
            if nxt and nxt.startswith(k):
                return self.named(self.exact[nxt]), 100, nxt, True
        options = self.unnamed(text)
        for option, picked in options:
            if option in self.exact:
                self.learn(text, picked)
                return self.named(self.exact[option]), 101, option, False
        cand = self.predict(k)
        if cand:
            return self.named(self.exact[cand]), 100, cand, True
        if early:
            # Search the entire index even after a scene jump, before fuzzy matching.
            for prefix, picked in [(k, ())] + options:
                if len(prefix) < (12 if picked else PARTIAL_MIN) or not any(c.isalpha() for c in prefix):
                    continue
                pos = bisect_left(self.prefixes, prefix)
                if pos < len(self.prefixes) and self.prefixes[pos].startswith(prefix):
                    if pos + 1 == len(self.prefixes) or not self.prefixes[pos + 1].startswith(prefix):
                        if picked:
                            self.learn(text, picked)
                        cand = self.prefixes[pos]
                        return self.named(self.exact[cand]), 100, cand, True
        if spoken and len(k) >= FUZZY_PREFIX:
            cand = self.noisy_prefix(k)
            if cand:
                return self.named(self.exact[cand]), 99, cand, True
        if len(k) >= 8 and self.long:
            from rapidfuzz import fuzz, process
            hit = process.extractOne(k, self.long, scorer=fuzz.ratio, score_cutoff=88)
            return (self.named(self.exact[hit[0]]), hit[1], hit[0], False) if hit else None
        return None

    def learn(self, text, picked):
        words = text.split()
        for i in picked:
            name = words[i].strip("\"'“”‘’(…[.,!?:;-")
            if name and name != self.names[SIBLING]:
                self.names[PLAYER] = name

    def translate(self, lines, span=None, details=False, spoken=False):
        found = []
        for i in range(len(lines)):
            for n in range(1, min(MAX_JOIN, len(lines) - i) + 1):
                hit = self.find(" ".join(t for t, _ in lines[i:i + n]), early=details,
                                spoken=spoken and i == 0)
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
        self.scope = None
        self.nested = None
        self.nested_checked = None
        self.focus = None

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
        lines = out.stdout.splitlines()
        if out.returncode != 0 or len(lines) < 2:
            rect = self.wayland_gamescope()
            if rect and not self.gamescope_in_front():
                return False
            if rect is False and not self.nested_checked[2]:
                self.explain("xdotool nie widzi aktywnego okna, a nie znalazłem gry uruchomionej przez gamescope: "
                             + (out.stderr.strip() or out.stdout.strip() or f"kod {out.returncode}"))
            return rect
        self.nested = None
        geo = dict(line.split("=", 1) for line in lines[1:] if "=" in line)
        try:
            pid = int(lines[1])
            if self.is_game(lines[0]):
                if not game_process.owns_game(pid, self.game_dir):
                    self.explain(f"Okno {lines[0]!r} (PID {pid}, {game_process.describe(pid)}) nie należy do procesu gry.")
                    return False
            elif not self.gamescope(pid):
                self.explain(f"Aktywne okno {lines[0]!r} (PID {pid}, {game_process.describe(pid)}) to nie gra"
                             + (" ani gamescope z grą w środku." if not game_process.is_gamescope(pid)
                                else ". To gamescope, ale nie znalazłem w nim procesu gry."))
                return False
            self.explain(f"Gra: okno {lines[0]!r}, PID {pid}.")
            self.window = int(geo["WINDOW"], 0)
            x, y, w, h = (int(geo[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
        except (KeyError, ValueError):
            return None
        return (x, y, w, h) if w > 64 and h > 64 else False

    def gamescope_in_front(self):
        """X11 sees no window when a native Wayland one is in front. Ask the desktop which one."""
        if self.focus is None:
            from app import wayland_focus
            self.focus = wayland_focus.Focus()
        pid = self.focus.active()
        if pid is None:
            self.explain("Nie wiem, które okno Wayland jest na wierzchu (ten pulpit tego nie podaje), "
                         "więc zakładam, że gamescope z grą.")
            return True
        if pid == self.nested or (pid and game_process.is_gamescope(pid)
                                  and game_process.runs_game_under(pid, self.game_dir)):
            self.explain(f"Na wierzchu jest gamescope z grą (PID {pid}).")
            return True
        self.explain(f"Na wierzchu jest inne okno Wayland (PID {pid}"
                     + (f", {game_process.describe(pid)}" if pid else "") + "), więc chowam napisy.")
        return False

    def explain(self, reason):
        if DEBUG and reason != getattr(self, "reason", None):
            self.reason = reason
            print("OKNO GRY: " + reason, flush=True)

    def wayland_gamescope(self):
        """The game in gamescope's own Wayland window, which X11 cannot see. Read its PipeWire picture."""
        now = time.monotonic()
        if self.nested_checked and now - self.nested_checked[0] < 2:
            _, rect, pid = self.nested_checked
        else:
            rect, pid = self.find_gamescope()
            self.nested_checked = (now, rect, pid)
        self.nested = pid if rect else None
        if rect:
            self.window = ("gamescope", pid)
        return rect

    def find_gamescope(self):
        pid = game_process.gamescope_game(self.game_dir)
        if not pid:
            return False, None
        options = game_process.gamescope_options(pid)
        full, width, height = game_process.gamescope_output(options)
        screen = window_capture.screen_for(width, height)
        about = (f"gamescope PID {pid} ({game_process.describe(pid)}), opcje {' '.join(options)!r}, "
                 f"pełny ekran: {'tak' if full else 'nie'}, wyjście {width}x{height}")
        if screen:
            self.explain(f"Gra w gamescope: {about}, ekran {screen}.")
            return screen, pid
        self.explain(f"Gra jest w gamescope ({about}), ale xrandr nie podał żadnego monitora.")
        return False, pid

    def gamescope(self, pid):
        """The game started with gamescope appears as a gamescope window."""
        now = time.monotonic()
        if self.scope and self.scope[0] == pid and now - self.scope[1] < 3:
            return self.scope[2]
        found = game_process.is_gamescope(pid) and game_process.runs_game_under(pid, self.game_dir)
        self.scope = (pid, now, found)
        return found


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
        self.pending_speech = False
        self.pending_since = None
        self.option_jobs = queue.Queue(maxsize=1)
        self.last = self.guess = self.guessed = None
        self.blocked = set()
        self.choices_at = 0.0
        self.menu_visible = False
        self.showing = False
        self.game = GameWindow()
        self.capture = None
        self.portal = None
        self.black_since = None
        self.cost = [0, 0, 0.0, 0.0]
        self.composite_worked = False
        self.capture_failures = 0
        self.generation = 0
        self.retry_ocr = threading.Event()
        self.points = None
        self.misses = 0
        self.saw_text = False
        self.epoch = 0
        self.lock = threading.Lock()

    def stop(self):
        self.stopped.set()
        if getattr(self.game, "focus", None) is not None:
            self.game.focus.close()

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

    def emit(self, found, at_once=False):
        """at_once: a menu, another window or a moved game window, not the end of a line."""
        if DEBUG and (bool(found) or self.showing):
            print("TŁUMACZENIE: " + (repr(found[0][0][0][:70]) if found else "chowam" + (" od razu" if at_once else "")), flush=True)
        self.showing = bool(found)
        self.on_text(HIDE_NOW if at_once and not found else found)

    @staticmethod
    def watch_area(points, shape):
        """The small part of the crop that holds the sampled letters."""
        import numpy as np
        y, x, dy, dx = points
        ys, xs = np.concatenate((y, dy)), np.concatenate((x, dx))
        top, left = max(0, int(ys.min()) - 2), max(0, int(xs.min()) - 2)
        bottom, right = min(shape[0], int(ys.max()) + 3), min(shape[1], int(xs.max()) + 3)
        return left, top, right, bottom

    @staticmethod
    def shifted(points, left, top):
        y, x, dy, dx = points
        return y - top, x - left, dy - top, dx - left

    def watch(self, image, area=None):
        original = points = self.points
        if points is not None and area is not None:
            points = self.shifted(points, area[0], area[1])
        if not self.showing or points is None or self.still_visible(image, points):
            self.misses = 0
            return
        self.misses += 1
        if self.misses < VANISH_FRAMES:
            return
        self.misses = 0
        with self.lock:
            if self.points is not original:
                return
            self.points = None
            self.epoch += 1
            self.arm_guess()
            self.emit([])
        self.retry_ocr.set()

    @classmethod
    def text_pixels(cls, image, points):
        if points is None:
            return None
        area = cls.watch_area(points, image.shape[:2])
        left, top, right, bottom = area
        return area, image[top:bottom, left:right, :3].copy()

    @staticmethod
    def same_text(image, reference):
        import numpy as np
        if reference is None:
            return False
        (left, top, right, bottom), pixels = reference
        current = image[top:bottom, left:right, :3]
        if current.shape != pixels.shape:
            return False
        return np.abs(current.astype(np.int16) - pixels).mean() < STILL

    @staticmethod
    def bright(image):
        return image[::2, ::2, :3].min(axis=2) >= TEXT_LEVEL

    @classmethod
    def new_letters(cls, image, letters):
        """Another line can appear beside the one on screen, outside the part watched for it."""
        import numpy as np
        if letters is None:
            return True
        now = cls.bright(image)
        return now.shape != letters.shape or np.count_nonzero(now & ~letters) > max(12, letters.sum() * .02)

    @staticmethod
    def has_text(roi):
        """Bright lettering survives the thumbnail. Skip OCR on frames without it."""
        import numpy as np
        return roi is None or np.count_nonzero(roi >= TEXT_LEVEL) >= 3

    @staticmethod
    def lower_priority():
        if sys.platform != "win32":
            try:
                os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
            except (AttributeError, OSError):
                pass

    def close_capture(self):
        if self.capture:
            self.capture.close()
            self.capture = None

    def close_portal(self):
        if self.portal:
            self.portal.close()
            self.portal = None

    def crop(self, width, height):
        left, top, right, bottom = self.dialogue_bounds(width, height)
        if getattr(self.matcher, "choices", None):
            left, top, right = int(width * .06), int(height * CHOICE_TOP), width
        return left, top, right, bottom

    def grab_area(self, sct, rect, area):
        """A small grab of the shown line, so the game is not read back every frame."""
        x, y, width, height = rect
        left, top, _, _ = self.crop(width, height)
        a, b, c, d = area
        if sys.platform == "win32":
            import numpy as np
            shot = sct.grab({"left": x + left + a, "top": y + top + b, "width": c - a, "height": d - b})
            return np.asarray(shot)
        if self.portal or not self.capture:
            return None
        return self.capture.grab(c - a, d - b, left + a, top + b)

    def grab(self, sct, rect):
        import numpy as np
        x, y, width, height = rect
        left, top, right, bottom = self.crop(width, height)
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

        if not self.portal and self.game.nested:
            node = window_capture.gamescope_node(self.game.nested)
            self.portal = window_capture.Portal(self.game.window, width, height, left, top,
                                                node if node is not None else "gamescope")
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
        if DEBUG and frame is not None:
            count, since = getattr(self, "frames", (0, time.monotonic()))
            if count == 0 or time.monotonic() - since >= 5:
                print(f"OBRAZ: {count + 1} klatek przez PipeWire, ostatnia {frame.shape[1]}x{frame.shape[0]}, "
                      f"jasność {int(frame[::8, ::8, :3].mean())}", flush=True)
                count, since = 0, time.monotonic()
            self.frames = (count + 1, since)
        if frame is None or self.game.poll() != rect or self.game.window != self.active_window:
            return None
        return frame, origin

    def run(self):
        try:
            self.lower_priority()
            self.active_window = None
            started = False
            last_roi = None
            last_read = 0.0
            last_grab, failures = 0.0, 0
            previous = None
            area_of, shape = [None, None], (0, 0)
            with ExitStack() as stack:
                stack.callback(self.close_capture)
                stack.callback(self.close_portal)
                sct = None
                if sys.platform == "win32":
                    import mss
                    sct = stack.enter_context(mss.mss())
                while not self.stopped.is_set():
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
                        with self.lock:
                            self.points = None
                            self.epoch += 1
                            if self.showing:
                                self.emit([], at_once=True)
                    if not rect:
                        self.stopped.wait(0.35)
                        continue
                    if not started:
                        threading.Thread(target=self.ocr_loop, daemon=True).start()
                        threading.Thread(target=self.option_loop, daemon=True).start()
                        started = True
                    if sys.platform == "win32" and self.showing and not self.excluded() and time.monotonic() - last_grab < SLOW_INTERVAL:
                        self.stopped.wait(CAPTURE_INTERVAL)
                        continue
                    points = self.points
                    since = time.monotonic() - last_grab
                    if self.showing and points is not None and since < FULL_INTERVAL and not self.retry_ocr.is_set():
                        if sys.platform != "win32" or self.excluded():
                            if area_of[0] is not points:
                                area_of[:] = [points, self.watch_area(points, shape)]
                            try:
                                small = self.grab_area(sct, rect, area_of[1])
                            except Exception:
                                small = None
                            if small is not None:
                                self.watch(small, area_of[1])
                                self.stopped.wait(CAPTURE_INTERVAL)
                                continue
                    elif not self.showing and not self.retry_ocr.is_set():
                        interval = CAPTURE_INTERVAL if self.guess or self.pending_speech else IDLE_INTERVAL
                        if since < interval:
                            self.stopped.wait(interval - since)
                            continue
                    last_grab = time.monotonic()
                    try:
                        result = self.grab(sct, rect)
                        if result is None:
                            self.stopped.wait(CAPTURE_INTERVAL)
                            continue
                        image, offset = result
                        failures = 0
                        self.cost[0] += 1
                        if DEBUG and self.cost[3] == 0:
                            self.cost[3] = time.monotonic()
                        elif DEBUG and time.monotonic() - self.cost[3] >= 10:
                            grabs, runs, spent, since = self.cost
                            took = time.monotonic() - since
                            print(f"KOSZT: {grabs / took:.1f} klatek/s, OCR {runs / took:.1f}/s, "
                                  f"średnio {1000 * spent / max(runs, 1):.0f} ms na OCR", flush=True)
                            self.cost = [0, 0, 0.0, time.monotonic()]
                    except ValueError:
                        raise
                    except Exception:
                        failures += 1
                        if failures >= 3:
                            raise
                        self.stopped.wait(1)
                        continue
                    shape = image.shape[:2]
                    self.watch(image)
                    if self.guess and not self.showing:
                        self.try_guess(image, offset)
                    roi = self.thumb(image)
                    now = time.monotonic()
                    if self.want_options(image, now):
                        try:
                            self.option_jobs.get_nowait()
                        except queue.Empty:
                            pass
                        self.option_jobs.put((self.generation, image, offset))
                    interval = .18 if self.showing or self.pending_speech else RECHECK_INTERVAL
                    changed = self.changed(last_roi, roi) and (self.showing or self.choices or self.has_text(roi))
                    if changed or self.retry_ocr.is_set() or now - last_read >= interval:
                        self.retry_ocr.clear()
                        last_read, last_roi = now, roi
                        try:
                            self.jobs.get_nowait()
                        except queue.Empty:
                            pass
                        self.queued_at = time.perf_counter()
                        self.jobs.put((self.generation, image, offset))
                    del image, result
                    self.stopped.wait(max(.01, CAPTURE_INTERVAL - (time.monotonic() - last_grab)))
        except Exception as error:
            self.stopped.set()
            self.on_error(error)

    def load_engine(self):
        import cv2
        from app import ocr_device
        cv2.setNumThreads(1)
        # Otherwise RapidOCR pads every short row to the longest one.
        return ocr_device.Engine(intra_op_num_threads=OCR_THREADS, inter_op_num_threads=1, rec_batch_num=1,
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
        result, self.elapse = engine(pixels, use_cls=False)
        self.saw_text = bool(result)
        panel = self.match_rows(self.lines(result, ox, oy, keep_speaker=True), pixels.shape, image, ox, oy, span)
        if panel or self.menu_visible or self.pending_speech:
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
        gold = np.count_nonzero((r>155) & (g>135) & (g-b>24) & (r-b>42))
        white = np.count_nonzero((b>160) & (g>160) & (r>160) & (abs(r-b)<35))
        return gold >= max(10, b.size*.016) and white < max(6, gold*.15)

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
    def speech_edge(colon, first, height):
        """Split the visible gap consistently, even when OCR adds a taller halo."""
        margin = max(3, min(height // 4, round((int(first) - int(colon)) * .4)))
        return max(int(colon) + 2, int(first) - margin)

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
        # Gold further right (a ribbon, a frame) is not the name.
        for end in [c for i, c in enumerate(gold) if i + 1 == len(gold) or gold[i + 1] - c > h]:
            after = white[white > end]
            if len(after) >= 2 and after[0] - end <= h:
                return ox + start + Reader.speech_edge(end, after[0], h)
        return edge

    @staticmethod
    def speech(row, image, edge, top, bottom, ox, oy):
        """Use the gold label's vertical centre, falling back to the first OCR row."""
        import numpy as np
        h = bottom - top
        center = (top + bottom) // 2
        ink_height = 0
        x = edge - ox
        strip = image[max(0, top-oy):bottom-oy, max(0, x-8*h):x, :3]
        if strip.size:
            b, g, r = strip.astype(np.int16).transpose(2, 0, 1)
            gold = (r > 145) & (g > 120) & (r-b > 42) & (g-b > 22)
            counts = gold.sum(axis=1)
            rows = np.flatnonzero(counts >= max(3, counts.max() * .18))
            if len(rows) >= max(3, h*.3) and gold.mean() < .36:
                center = max(top, oy) + (int(rows[0]) + int(rows[-1]) + 1) // 2
                ink_height = int(rows[-1] - rows[0]) + 1
        return Speech(*row, center, h, ink_height)

    @staticmethod
    def line_start(image, box, ox, oy):
        """Follow white letters left of an OCR fragment back to where its line starts."""
        import numpy as np
        left, top, _, bottom = box[4:]
        h, x = bottom - top, left - ox
        if h < 8 or x <= 0 or bottom <= oy:
            return left
        strip = image[max(0, top - oy):bottom - oy, :x, :3]
        if not strip.size:
            return left
        b, g, r = strip.astype(np.int16).transpose(2, 0, 1)
        white = ((b > 150) & (g > 150) & (r > 150) & (abs(r - b) < 35)).sum(axis=0) >= 2
        gold = ((r > 145) & (g > 120) & (r - b > 42) & (g - b > 22)).sum(axis=0) >= 2
        start, gap = x, 0
        for c in range(x - 1, -1, -1):
            if gold[c]:
                break
            if white[c]:
                start, gap = c, 0
            else:
                gap += 1
                if gap > 1.2 * h:
                    break
        return ox + start if start < x else left

    def match_rows(self, rows, shape, image, ox, oy, span):
        # Filter before joining OCR lines so adjacent keys cannot form a dialogue prefix.
        lines = []
        self.pending_speech = False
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
        speaker_y = None
        for text, box in rows:
            if (box[0]-ox >= width*.55 and key(text) in choices):
                continue
            if choice_bottom and (box[1] + box[3]) / 2 - oy <= choice_bottom:
                continue
            if self.gold_label(image, box, ox, oy, width, height):
                edge = ox + round((box[2]-ox)*image.shape[1]/width) + 2
                speaker_edge = max(edge, speaker_edge or edge)
                speaker_y = (box[1]+box[3])/2
                continue
            text, edge = self.split_speaker(text, box, image, ox, oy, width, height)
            if edge is not None:
                speaker_edge = max(edge, speaker_edge or edge)
                speaker_y = (box[1]+box[3])/2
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
            # Restore absolute screen coordinates after OCR downsampling.
            scaled = (ox + round((box[0]-ox)*image.shape[1]/width),
                      oy + round((box[1]-oy)*image.shape[0]/height),
                      ox + round((box[2]-ox)*image.shape[1]/width),
                      oy + round((box[3]-oy)*image.shape[0]/height))
            if (not caption and len(words) <= 4 and text.strip()[-1].isalnum()
                    and (len(words) == 1 or all(w[0].isupper() for w in words))):
                # A word beside a speaker is often the first visible part of
                # a sentence. Keep rejecting isolated HUD names and buttons.
                beside = (speaker_y is not None and box[1] <= speaker_y <= box[3]
                          and abs(scaled[0]-speaker_edge) <= 2*(scaled[3]-scaled[1]))
                wrapped = (speaker_edge is not None and lines
                           and abs(scaled[0]-speaker_edge) <= scaled[3]-scaled[1]
                           and 0 < scaled[1]-lines[-1][1][1] <= 2*(scaled[3]-scaled[1]))
                if not beside and not wrapped and (lines or not self.name_boundary(image, scaled, ox, oy)):
                    continue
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
        speech_image, speech_ox = image, ox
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
        hits = self.matcher.translate(lines, span, details=True, spoken=speaker_edge == ox)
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
            first = lines[0][1]
            row = self.speech(row, speech_image, ox, first[1], first[3], speech_ox, oy)
            panel = [(row, (*box[:4], ox, *box[5:]), size)]
        elif panel:
            row, box, size = panel[0]
            panel = [(row, (*box[:4], self.line_start(image, box, ox, oy), *box[5:]), size)]
        if choice_bottom and not panel:
            self.menu_visible = True
        # Don't run a second, cinematic OCR pass while a speaker is typing.
        # A static unrecognised label should not keep the fast scan running.
        if speaker_edge == ox and not panel and not self.menu_visible:
            now = time.monotonic()
            if self.pending_since is None:
                self.pending_since = now
            self.pending_speech = now - self.pending_since < 1.0
        else:
            self.pending_since = None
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
    def option_letters(image):
        """Answer options can stand alone, above an empty dialogue strip."""
        h, w = image.shape[:2]
        bottom = round(h * (.65-CHOICE_TOP)/(1-CHOICE_TOP))
        area = image[:bottom:4, :round(w * .88 / .94):4, :3]
        return area.size > 0 and int((area.min(axis=2) >= TEXT_LEVEL).sum()) >= 12

    def dialogue_letters(self, image):
        h, w = image.shape[:2]
        top = round(h * (.65-CHOICE_TOP)/(1-CHOICE_TOP))
        strip = image[top::4, :round(w * .88 / .94):4, :3]
        return strip.size > 0 and int((strip.min(axis=2) >= TEXT_LEVEL).sum()) >= 12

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

    def option_loop(self):
        """Its own OCR for the answer column, so a new line never waits for it."""
        try:
            self.lower_priority()
            engine = self.load_engine()
            generation = None
            while not self.stopped.is_set():
                try:
                    job, image, (ox, oy) = self.option_jobs.get(timeout=0.2)
                except queue.Empty:
                    continue
                if job != generation:
                    generation = job
                    self.choice_seen.clear()
                if job != self.generation:
                    continue
                now = time.monotonic()
                options = self.scan_choices(engine, image, ox, oy, now)
                if job == self.generation:
                    self.choices = options
                    if options:
                        self.choices_at = now
                self.stopped.wait(.05)
        except Exception as error:
            self.stopped.set()
            self.on_error(error)

    def want_options(self, image, now):
        if not getattr(self.matcher, "choices", None) or now < self.next_choice_scan:
            return False
        if not (self.choices or self.showing or self.dialogue_letters(image) or self.option_letters(image)):
            return False
        self.next_choice_scan = now + (.32 if self.choices else .52)
        return True

    def arm_guess(self):
        """When a line goes away, prepare the line that comes next in its scene."""
        following = getattr(self.matcher, "following", None)
        last = self.last
        if not isinstance(following, dict) or not last or self.guessed or len(last[1]) != 8:
            return
        row, box, size = last
        nxt = following.get(row[1])
        scene = self.matcher.scene.get(nxt)
        if (not nxt or scene in self.blocked or self.choices or time.monotonic() - self.choices_at < 2
                or self.matcher.exact[nxt].startswith(MISSING)):
            return
        ratio = (box[6] - box[4]) / max(1, len(row[1]))
        self.guess = (nxt, self.matcher.named(self.matcher.exact[nxt]), box, size, ratio,
                      time.monotonic() + 1.2, scene)

    @staticmethod
    def name_end(row, height):
        """Where the white speech starts after the gold speaker name and its colon, if a name is there."""
        import numpy as np
        if not row.size:
            return None
        b, g, r = row[..., :3].astype(np.int16).transpose(2, 0, 1)
        gold = np.flatnonzero(((r > 145) & (g > 120) & (r - b > 42) & (g - b > 22)).sum(axis=0) >= 2)
        white = np.flatnonzero(((b > 155) & (g > 155) & (r > 155) & (abs(r - b) < 35)).sum(axis=0) >= 2)
        run_start = None
        for i, c in enumerate(gold):
            if run_start is None:
                run_start = c
            last = i + 1 == len(gold) or gold[i + 1] - c > height
            if last:
                after = white[(white > c) & (white <= c + 1.2 * height)]
                if c - run_start >= height and len(after):
                    return Reader.speech_edge(c, after[0], height)
                run_start = None
        return None

    def try_guess(self, image, offset):
        """Show the expected line as soon as new letters appear where the last one was."""
        import numpy as np
        nxt, text, box, size, ratio, deadline, scene = self.guess
        if time.monotonic() > deadline:
            self.guess = None
            return
        ox, oy = offset
        x1, y1, x2, y2, left, top, right, bottom = box
        line_h = max(8, min(bottom - top, round(size / .68) + 2))
        if self.last and isinstance(self.last[0], Speech):
            line_h = self.last[0].height
        h, w = image.shape[:2]
        t, b = max(0, int(top - oy)), min(h, int(top - oy + line_h))
        c0 = min(w, int(x2 - ox))
        if b - t < 8 or c0 <= 0:
            return
        start = self.name_end(image[t:b, :c0], line_h)
        named = start is not None
        if start is None:
            start = max(0, int(min(left, x1) - ox))
        else:
            x1 = ox + start
        band = image[t:b, start:c0, :3]
        bright = band.min(axis=2) >= TEXT_LEVEL
        if int(bright.sum()) < 12:
            return
        cols = np.flatnonzero(bright.any(axis=0))
        l, r = start + int(cols[0]), start + int(cols[-1]) + 1
        fading = image[t:b, max(start, l - 2 * line_h):l, :3].min(axis=2) >= TEXT_LEVEL * .7
        lit = np.flatnonzero(fading.any(axis=0))
        if len(lit):
            l = max(start, l - 2 * line_h) + int(lit[0])
        expected = len(nxt) * ratio
        if r - l > expected * 1.3 + 2 * line_h and expected < x2 - ox - l:
            return
        typed = 1 if r - l >= expected else max(.01, (r - l) / max(1.0, expected))
        row = (text, nxt, typed)
        if named:
            # The previous speaker's width cannot confirm a complete line.
            l = start
            row = self.speech((text, nxt, min(typed, .99)), image, start + ox, t + oy, b + oy, ox, oy)
        found = [(row, (x1, y1, x2, y2, l + ox, t + oy, r + ox, b + oy), size)]
        with self.lock:
            if self.showing or self.guess is None:
                return
            self.guess = None
            self.guessed = (nxt, scene)
            self.emit(found)
        if DEBUG:
            print(f"ZGADUJĘ: {text[:60]!r}", flush=True)
        self.retry_ocr.set()

    def judge_guess(self, source):
        if not self.guessed:
            return
        nxt, scene = self.guessed
        self.guessed = None
        if source != nxt:
            self.blocked.add(scene)
        if DEBUG:
            print("ZGADYWANIE: " + ("trafione" if source == nxt else "pudło, w tej scenie już nie zgaduję"), flush=True)

    def ocr_loop(self):
        try:
            self.lower_priority()
            engine = self.load_engine()
            last_generation = missing_since = None
            visible = hidden = None
            confirm_return = False
            epoch = self.epoch
            settled = False
            reference = letters = None
            unconfirmed, confirmed_at = 0, 0.0
            while not self.stopped.is_set():
                try:
                    generation, image, (ox, oy) = self.jobs.get(timeout=0.2)
                except queue.Empty:
                    continue
                if generation != self.generation:
                    continue
                if last_generation != generation:
                    if last_generation is not None:
                        self.guess = self.guessed = None
                    last_generation = generation
                    last_check = 0.0
                    unconfirmed = 0
                    missing_since = visible = hidden = None
                    confirm_return = False
                if epoch != self.epoch:
                    epoch = self.epoch
                    if visible:
                        hidden = (visible, time.monotonic())
                    visible = missing_since = None
                    confirm_return = False
                points = self.points
                started = time.perf_counter()
                # Avoid re-running the models on an unchanged, fully read line.
                # Periodically check for new options and additional words.
                waited = started - last_check
                if (self.showing and points is not None and self.still_visible(image, points)
                        and (waited < .23 or (settled and not self.choices and waited < SETTLED_RECHECK
                                              and self.same_text(image, reference)
                                              and not self.new_letters(image, letters)))):
                    continue
                last_check = started
                ocr_started = time.perf_counter() if DEBUG else 0
                self.elapse = None
                self.saw_text = False
                found = self.read_frame(engine, image, ox, oy, generation)
                if DEBUG:
                    took = time.perf_counter() - ocr_started
                    self.cost[1] += 1
                    self.cost[2] += took
                    if found and found[0][0][1] != visible:
                        parts = list(self.elapse) if isinstance(self.elapse, (list, tuple)) else []
                        det, _, rec = (parts + [0, 0, 0])[:3]
                        print(f"OPÓŹNIENIE nowej kwestii: klatka czekała {1000 * (ocr_started - getattr(self, 'queued_at', ocr_started)):.0f} ms, "
                              f"odczyt {1000 * took:.0f} ms (wykrywanie {1000 * (det or 0):.0f}, rozpoznawanie {1000 * (rec or 0):.0f}, "
                              f"reszta {1000 * (took - (det or 0) - (rec or 0)):.0f})", flush=True)
                if self.stopped.is_set() or generation != self.generation:
                    continue
                if epoch != self.epoch:
                    # The screen changed while this frame was being read.
                    self.retry_ocr.set()
                    continue
                now = time.monotonic()
                if self.menu_visible:
                    # A menu is a scene change, not a transient OCR miss.
                    missing_since = visible = hidden = None
                    confirm_return = False
                    with self.lock:
                        self.points = None
                        self.guess = self.guessed = None
                        if self.showing:
                            self.emit([], at_once=True)
                elif found:
                    # A fading line can briefly be recognized again after it has gone.
                    source = found[0][0][1]
                    self.judge_guess(source)
                    unconfirmed, confirmed_at = 0, now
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
                    settled = found[0][0][2] >= 1
                    reference = self.text_pixels(image, points)
                    letters = self.bright(image)
                    with self.lock:
                        if epoch != self.epoch:
                            self.retry_ocr.set()
                            continue
                        self.points = points
                        visible = source
                        if settled:
                            self.last = found[0]
                        self.emit(found)
                else:
                    confirm_return = False
                    if self.showing:
                        # Time the gap from the first failed read. A still frame may
                        # have gone several seconds without needing another OCR pass.
                        if self.still_visible(image, points):
                            missing_since = None
                            if self.saw_text and visible is not None:
                                unconfirmed += 1
                                if unconfirmed >= UNCONFIRMED_READS and now - confirmed_at >= UNCONFIRMED_LIMIT:
                                    if DEBUG:
                                        print(f"TŁUMACZENIE: {unconfirmed} odczyty nie potwierdziły kwestii na ekranie, chowam ją",
                                              flush=True)
                                    unconfirmed, hidden = 0, (visible, now)
                                    self.judge_guess(None)
                                    with self.lock:
                                        self.points = None
                                        self.emit([])
                                    self.retry_ocr.set()
                            continue
                        if missing_since is None:
                            missing_since = now - (time.perf_counter() - started)
                        # End promptly if we have visual evidence that the line
                        # vanished. Without it, tolerate a longer OCR gap.
                        grace = 1.0 if self.guessed else .22 if points is not None else MISS_GRACE
                        if now - missing_since >= grace:
                            hidden = (visible, now)
                            wrong = self.guessed is not None
                            self.judge_guess(None)
                            with self.lock:
                                self.points = None
                                self.emit([], at_once=wrong)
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
        self.hidden = False
        self.anchor = None
        self.last_bounds = None
        self.shown_at = self.hide_at = None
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
        for (win, canvas), (row, box, line_h) in zip(self.pool, self.shown):
            self.draw(win, canvas, row[0], box, line_h, getattr(row, "center", None))

    def enlarge(self, win, canvas, box, center):
        """Cover more of the English line without re-wrapping the Polish text."""
        x1, y1, x2, y2, left, top, right, bottom = box
        x, y, w, h = self.last_bounds
        nx, ny = min(x, max(x1, left - 2)), min(y, max(y1, top - 2))
        if center is not None:
            # A later OCR box can include part of the name or a larger halo.
            # Keep the original label and grow only rightwards and downwards.
            nx, ny = x, y
        grown = (nx, ny, min(max(x + w, right + 2), x2) - nx, min(max(y + h, bottom + 2), y2) - ny)
        if grown != self.last_bounds:
            self.last_bounds = grown
            if center is None:
                px, py, ty = canvas.placing
                canvas.coords(canvas.label, px, py + max(0, (grown[3] - ty - py) // 2))
            canvas.configure(width=grown[2], height=grown[3])
            bubble_style.paint(canvas, grown[2], grown[3], self.colors)
            win.geometry(f"{grown[2]}x{grown[3]}+{nx}+{ny}")
        if not self.hidden and not win.winfo_ismapped():
            win.deiconify()
            win.lift()

    def draw(self, win, canvas, text, box, line_h, center=None):
        x1, y1, x2, y2, left, top, right, bottom = box
        if (getattr(self, "anchor", None) and self.last_bounds
                and getattr(canvas, "frozen", None) == (text, self.colors)):
            return self.enlarge(win, canvas, box, center)
        area_x, area_y = x1, y1
        if getattr(self, "anchor", None):
            x1, y1 = self.anchor
        else:
            # The speaker's name stands left of the line: never cover it.
            x1 = max(x1, left - 2)
        limit_w, limit_h = x2-x1, y2-y1
        px, py = max(7, round(line_h*.45)), max(4, round(line_h*.25))
        layout = (box, text, line_h, self.colors, getattr(self, "anchor", None), center)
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
            if center is not None:
                # Align the first Polish line, independently of how many
                # rows of English the background has to cover.
                first_h = min(ty - py, round(size * 1.4))
                y = max(y1, min(y2-h, top-2, center-py-first_h//2))
                h = min(limit_h, max(h, bottom-y+2))
            # A correction of the recognized text may require more space,
            # but must never recenter the window or the first word.
            if getattr(self, "anchor", None):
                x = min(self.anchor[0], max(area_x, left-2))
                y = min(self.anchor[1], max(area_y, top-2))
                w = min(max(w, right-x+4), x2-x)
                h = min(max(h, bottom-y+4), y2-y)
            self.last_bounds = (x, y, w, h)
            canvas.frozen = (text, self.colors)
            canvas.label, canvas.placing = label, (px, py, ty)
            canvas.configure(width=w, height=h)
            label_y = py + max(0, (h - ty - py) // 2)
            if center is not None:
                label_y = max(2, min(center-y-first_h//2, h-(ty-py)-2))
            canvas.coords(label, px, label_y)
            bubble_style.paint(canvas, w, h, self.colors)
            win.geometry(f"{w}x{h}+{x}+{y}")
        if not self.hidden and not win.winfo_ismapped():
            win.deiconify()
            win.lift()
        if DEBUG:
            win.update_idletasks()
            print(f"DYMEK: {win.winfo_width()}x{win.winfo_height()}+{win.winfo_rootx()}+{win.winfo_rooty()}, "
                  f"widoczny={bool(win.winfo_ismapped())}, ukryty={self.hidden}", flush=True)

    @staticmethod
    def reading_time(text):
        return min(READ_MAX, max(READ_MIN, READ_BASE + len(text) * READ_PER_CHAR))

    def tick(self):
        """Hide a line that was kept on screen to be read, once its reading time is over."""
        if self.hide_at is not None and time.monotonic() >= self.hide_at:
            self.show([], at_once=True)

    def reserve(self, row, box, line_h):
        """Room for the whole English line, from its known length, before the game has typed it out."""
        if len(box) != 8 or row[2] >= 1 or not row[1]:
            return box
        x1, y1, x2, y2, left, top, right, bottom = box
        rows = max(1, round((bottom - top) / max(1, line_h * 1.4)))
        learned = getattr(self, "letter", None)
        if isinstance(row, Speech):
            # A short first read (especially a scene prediction) often has
            # a much tighter detector box than a complete line.
            estimate = max(line_h * .60, min(row.height * .45, row.ink_height * .63))
            letter = max(estimate, min(learned or row.height * LETTER_EM, estimate * 1.25))
        else:
            letter = learned or LETTER_EM * (bottom - top) / rows
        full = round(self.chars(row[1]) * letter) + 6
        if row[2] >= .4:
            full = max(full, round((right - left) / row[2]))
        full = max(full, right - left)
        if left - x1 <= 3*line_h:
            width = min(x2 - left, full)
            start_x = left
        else:
            width = min(x2 - x1, max(abs(x1 + x2 - 2*left), full))
            start_x = min(left, (x1 + x2 - width) // 2)
        if isinstance(row, Speech):
            # The game wraps at word boundaries, before reaching the edge.
            available = x2 - left
            if available > 0 and full >= available * .93:
                width = available
                pitch = max(round(line_h * 1.6), round(letter * 2.7), row.height)
                extra = min(3, int(full / (.93 * available)))
                bottom = min(y2, max(bottom, top + row.height + extra * pitch))
        elif left - x1 <= 3*line_h and full > (x2-left) * 1.15 and rows == 1:
            bottom = min(y2, bottom + max(line_h, bottom-top))
        return (x1, y1, x2, y2, start_x, top, start_x + width, bottom)

    def chars(self, source):
        return getattr(self, "lengths", {}).get(source) or round(len(source) * 1.25)

    def learn(self, row, box, line_h):
        """Remember how wide one letter of English is in this game window."""
        if len(box) != 8 or row[2] < 1 or len(row[1]) < 8:
            return
        height = row.height if isinstance(row, Speech) else line_h * 1.4
        if box[7] - box[5] > height * 1.5:
            return
        seen = (box[6] - box[4] - 6) / self.chars(row[1])
        old = getattr(self, "letter", None)
        self.letter = seen if old is None else old * .7 + seen * .3

    def show(self, found, at_once=False):
        if found:
            self.hide_at = None
        elif self.shown and not at_once and not self.choices:
            # The game may take a line away before it can be read. Keep it for
            # its reading time, counted from when it first appeared here.
            deadline = (self.shown_at or 0) + self.reading_time(self.shown[0][0][0])
            if time.monotonic() < deadline:
                self.hide_at = deadline
                return
        if not found:
            self.hide_at = None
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
                # none of it shows around the window.
                if self.last_bounds:
                    x, y, w, h = self.last_bounds
                    self.learn(found[0][0], new, found[0][2])
                    inside = new[4]+1 >= x and new[5]+1 >= y and new[6] <= x+w-1 and new[7] <= y+h-1
                    new = new if inside else self.reserve(found[0][0], new, found[0][2])
                    l, t = min(old[4], new[4]), min(old[5], new[5])
                    r, b = max(old[6], new[6]), max(old[7], new[7])
                    if not inside:
                        row, _, size = self.shown[0]
                        box = (min(old[0], new[0]), min(old[1], new[1]), *old[2:4], l, t, r, b)
                        self.shown = [(row, box, size)]
                        self.anchor = self.last_bounds[:2]
                        win, canvas = self.pool[0]
                        self.draw(win, canvas, row[0], box, size, getattr(row, "center", None))
                return
        elif found and found[0][0][2] < 1 and len(found[0][1]) == 8:
            row, box, line_h = found[0]
            found = [(row, self.reserve(row, box, line_h), line_h)]
        elif found:
            self.learn(*found[0])
        if found == self.shown:
            return
        if found and len(found) == len(self.shown):
            if all(new[0][:2] == old[0][:2] and new[0][2] <= old[0][2]
                   and max(abs(a - b) for a, b in zip(new[1], old[1])) <= 6
                   for new, old in zip(found, self.shown)):
                return
        if found and not (self.shown and found[0][0][1] == self.shown[0][0][1]):
            self.shown_at = time.monotonic()
        keep_anchor = False
        if self.last_bounds and self.shown and found:
            old_row, old_box, old_h = self.shown[0]
            row, new_box, new_h = found[0]
            if len(old_box) == len(new_box) == 8 and old_box[2:4] == new_box[2:4]:
                old_src, new_src = old_row[1], row[1]
                same_start = old_src.startswith(new_src) or new_src.startswith(old_src)
                same_line = abs(old_box[5]-new_box[5]) <= max(old_h, new_h)
                if same_line and row[2] < 1 and old_src.startswith(new_src) and len(old_src) > len(new_src) >= 5:
                    # A dropped suffix is not a new line. Avoid redrawing
                    # on a shorter match from the same words.
                    return
                # A new prediction on the same baseline may belong to a
                # different speaker. Only pin matching dialogue prefixes.
                keep_anchor = same_start
        self.anchor = self.last_bounds[:2] if keep_anchor else None
        self.shown = found
        while len(self.pool) < len(found):
            self.pool.append(self.make())
        for (win, canvas), (row, box, line_h) in zip(self.pool, found):
            self.draw(win, canvas, row[0], box, line_h, getattr(row, "center", None))
        for win, _ in self.pool[len(found):]:
            win.withdraw()

    def show_choices(self, choices):
        if choices == self.choices:
            return
        self.choices = choices
        if choices and self.hide_at is not None:
            self.show([], at_once=True)
        if choices and self.shown:
            text, src, _ = self.shown[0][0]
            if any(text == item[0] for item in choices):
                self.show([])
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
        self.show([], at_once=True)

    def blank(self, hidden):
        self.hidden = hidden
        for win, _ in self.pool[:len(self.shown)] + self.choice_pool[:len(self.choices)]:
            if hidden:
                win.withdraw()
            else:
                win.deiconify()
                win.lift()
