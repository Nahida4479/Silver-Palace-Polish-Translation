import re
import sys
import threading

from app.theme import rounded

INTERVAL = 1.0
OCR_THREADS = 2
STILL = 4
MAX_JOIN = 4
RED, BORDER, TEXT = "#a3122a", "#ff5c77", "#ffffff"
KEY = "#010203"
VARIANT = re.compile(r'<InputTypeOnly Type="Keyboard">(.*?)</InputTypeOnly>', re.S)
GENDER = re.compile(r"\{(\w*)\}\|(?:gender)?\(([^()]*)\)")
GENDER_TAG = re.compile(r"<Gender\s+M=\{([^{}]*)\}\s+F=\{([^{}]*)\}>")
TAG = re.compile(r"<[^<>]*>")
SPEAKER = re.compile(r"[^:|]{1,30}\|[^:|]{1,40}:\s*")
PLACEHOLDER = re.compile(r"\{[^{}]*\}")


def clean(text, female=False):
    variant = VARIANT.search(text)
    text = variant.group(1) if variant else text

    def pick(match):
        options = match.group(2).split(",")
        return options[min(int(female != ("Second" in match.group(1))), len(options) - 1)]

    text = GENDER_TAG.sub(lambda m: m.group(2 if female else 1), GENDER.sub(pick, text))
    text = PLACEHOLDER.sub("…", TAG.sub("", text)).strip()
    if re.fullmatch(r"\S(\s+\S)+", text) and re.search(r"\S {2}\S", text):
        text = " ".join("".join(word.split()) for word in re.split(r"\s{3,}", text))
    return re.sub(r"\s+", " ", text)


def key(text):
    return re.sub(r"[\W_]+", "", text.lower())


MISSING = "\0"


class Matcher:
    def __init__(self, pairs, female=False):
        self.exact = {}
        for en, pl in sorted(pairs, key=lambda pair: (pair[1] is None, "{" in pair[0])):
            source = clean(en, female)
            k = key(source)
            if len(source.split()) >= 2 and len(k) >= 3:
                self.exact.setdefault(k, clean(pl, female) if pl is not None else MISSING + source)
        self.long = [k for k in self.exact if len(k) >= 8]
        self.translated = sum(not v.startswith(MISSING) for v in self.exact.values())

    def __len__(self):
        return len(self.exact)

    def find(self, text):
        k = key(text)
        if k in self.exact:
            return self.exact[k], 101
        if len(k) >= 8 and self.long:
            from rapidfuzz import fuzz, process
            hit = process.extractOne(k, self.long, scorer=fuzz.ratio, score_cutoff=88)
            return (self.exact[hit[0]], hit[1]) if hit else None
        return None

    def translate(self, lines):
        found = []
        for i in range(len(lines)):
            for n in range(1, min(MAX_JOIN, len(lines) - i) + 1):
                hit = self.find(" ".join(t for t, _ in lines[i:i + n]))
                if hit:
                    found.append((hit[1], n, i, hit[0]))
        out, used = [], set()
        for _, n, i, text in sorted(found, key=lambda f: (-f[0], -f[1])):
            if used.isdisjoint(range(i, i + n)):
                used.update(range(i, i + n))
                boxes = [b for _, b in lines[i:i + n]]
                box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
                out.append((i, text, box, sum(b[3] - b[1] for b in boxes) / n))
        return [(text, box, h) for _, text, box, h in sorted(out)]


class Reader(threading.Thread):

    def __init__(self, matcher, on_text, on_error, blank=None):
        super().__init__(daemon=True)
        self.matcher, self.on_text, self.on_error = matcher, on_text, on_error
        self.blank = blank
        self.stopped = threading.Event()

    def stop(self):
        self.stopped.set()

    @staticmethod
    def lines(result):
        found = []
        for box, text in zip(result.boxes if result.boxes is not None else [], result.txts or []):
            xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
            x1, x2 = min(xs), max(xs)
            speaker = SPEAKER.match(text)
            if speaker and len(text) > speaker.end():
                x1 += (x2 - x1) * speaker.end() / len(text)
                text = text[speaker.end():]
            found.append((round(min(ys) / 12), min(xs), text, (x1, min(ys), x2, max(ys))))
        return [(text, box) for _, _, text, box in sorted(found)]

    def grab(self):
        from PIL import ImageGrab
        if self.blank:
            self.blank(True)
        try:
            return ImageGrab.grab()
        finally:
            if self.blank:
                self.blank(False)

    @staticmethod
    def thumb(image):
        import numpy as np
        w, h = image.size
        return np.asarray(image.convert("L").resize((max(16, w // 8 // 16 * 16), max(16, h // 8 // 16 * 16))), dtype=np.int16)

    @staticmethod
    def changed(old, new):
        if old is None or old.shape != new.shape:
            return True
        diff = abs(new - old)
        h, w = diff.shape
        return diff.reshape(h // 16, 16, w // 16, 16).mean(axis=(1, 3)).max() >= STILL

    def run(self):
        try:
            import time
            import numpy as np
            from rapidocr import RapidOCR
            engine = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": OCR_THREADS,
                                      "EngineConfig.onnxruntime.inter_op_num_threads": 1})
            last, failures = None, 0
            while not self.stopped.is_set():
                start = time.monotonic()
                try:
                    image = self.grab()
                    failures = 0
                except OSError:
                    failures += 1
                    if failures >= 5:
                        raise
                    self.stopped.wait(2)
                    continue
                small = self.thumb(image)
                if self.changed(last, small):
                    result = engine(np.asarray(image.convert("RGB")))
                    if not self.stopped.is_set():
                        self.on_text(self.matcher.translate(self.lines(result)))
                last = small
                self.stopped.wait(max(INTERVAL, 2 * (time.monotonic() - start)))
        except Exception as error:
            self.on_error(error)


class Bubbles:

    def __init__(self, root, family):
        self.root, self.family, self.pool, self.shown = root, family, [], []
        self.excluded = sys.platform == "win32"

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
            user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x80000 | 0x20)
            if not user32.SetWindowDisplayAffinity(hwnd, 0x11):
                self.excluded = False
        return win, canvas

    def draw(self, win, canvas, text, box, line_h):
        x1, y1, x2, y2 = box
        pad = max(6, int(line_h * 0.3))
        canvas.delete("all")
        item = canvas.create_text(pad, pad, anchor="nw", text=text, fill=TEXT, width=max(x2 - x1, 160),
                                  font=(self.family, -max(13, int(line_h * 0.7)), "bold"))
        w = int(max(canvas.bbox(item)[2], x2 - x1) + pad * 2)
        h = int(max(canvas.bbox(item)[3], y2 - y1) + pad * 2)
        canvas.configure(width=w, height=h)
        canvas.tag_lower(canvas.create_polygon(rounded(1, 1, w - 1, h - 1, min(18, h // 2)), smooth=True, fill=RED, outline=BORDER, width=2))
        win.geometry(f"{w}x{h}+{int(x1 - pad)}+{int(y1 - pad)}")
        win.deiconify()
        win.lift()

    def show(self, found):
        if [t for t, _, _ in found] == [t for t, _, _ in self.shown]:
            return
        self.shown = found
        while len(self.pool) < len(found):
            self.pool.append(self.make())
        for (win, canvas), (text, box, line_h) in zip(self.pool, found):
            self.draw(win, canvas, text, box, line_h)
        for win, _ in self.pool[len(found):]:
            win.withdraw()

    def hide(self):
        self.show([])

    def blank(self, hidden):
        for win, _ in self.pool[:len(self.shown)]:
            if hidden:
                win.withdraw()
            else:
                win.deiconify()
                win.lift()
