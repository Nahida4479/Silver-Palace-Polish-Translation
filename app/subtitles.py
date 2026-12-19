"""Napisy OCR do fabuły: zrzut ekranu -> angielski dialog -> polskie tłumaczenie w czerwonej chmurce w tym samym miejscu. Pliki gry nie są zmieniane."""
import re
import sys
import threading

from app.theme import rounded

INTERVAL = 0.8  # s między zrzutami
MAX_JOIN = 4  # dialog bywa w kilku wierszach
RED, BORDER, TEXT = "#a3122a", "#ff5c77", "#ffffff"
KEY = "#010203"  # kolor przezroczysty (Windows): zaokrąglone rogi chmurki
VARIANT = re.compile(r'<InputTypeOnly Type="Keyboard">(.*?)</InputTypeOnly>', re.S)
GENDER = re.compile(r"\{[^{}]*\}\|(?:gender)?\(([^,()]*),[^()]*\)")
TAG = re.compile(r"<[^<>]*>")
PLACEHOLDER = re.compile(r"\{[^{}]*\}")


def clean(text):
    """Tekst tak, jak wygląda w grze: wariant klawiatury, forma męska, bez znaczników."""
    variant = VARIANT.search(text)
    text = variant.group(1) if variant else text
    text = PLACEHOLDER.sub("…", TAG.sub("", GENDER.sub(r"\1", text))).strip()
    if re.fullmatch(r"\S(\s+\S)+", text) and re.search(r"\S {2}\S", text):  # rozstrzelone "C  L  I  C  K     T  O"
        text = " ".join("".join(word.split()) for word in re.split(r"\s{3,}", text))
    return re.sub(r"\s+", " ", text)


def key(text):
    return re.sub(r"[\W_]+", "", text.lower())


class Matcher:
    def __init__(self, pairs):
        """pairs: [(angielski tekst z gry, tłumaczenie)]"""
        self.exact = {}
        for en, pl in sorted(pairs, key=lambda pair: "{" in pair[0]):  # ten sam tekst bez zmiennych ma pierwszeństwo
            k = key(clean(en))
            if len(clean(en).split()) >= 2 and len(k) >= 3:  # jedno słowo ("Confirm.") myliłoby się z przyciskami
                self.exact.setdefault(k, clean(pl))
        self.long = [k for k in self.exact if len(k) >= 8]  # krótkich nie zgadujemy: za dużo pomyłek

    def __len__(self):
        return len(self.exact)

    def find(self, text):
        """-> (tłumaczenie, wynik 0-101; 101 = dokładnie) albo None"""
        k = key(text)
        if k in self.exact:
            return self.exact[k], 101
        if len(k) >= 8 and self.long:
            from rapidfuzz import fuzz, process
            hit = process.extractOne(k, self.long, scorer=fuzz.ratio, score_cutoff=88)
            return (self.exact[hit[0]], hit[1]) if hit else None
        return None

    def translate(self, lines):
        """lines: [(tekst, (x1, y1, x2, y2))] w kolejności czytania. Dialog bywa w kilku wierszach, a obok są np. imiona,
        więc wybieramy najlepiej pasujące, nienakładające się grupy wierszy.
        -> [(tłumaczenie, prostokąt angielskiego tekstu, wysokość wiersza)]"""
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
    """Wątek: zrzut ekranu, OCR, dopasowanie. Wynik idzie do on_text (z tego wątku)."""

    def __init__(self, matcher, on_text, on_error, blank=None):
        super().__init__(daemon=True)
        self.matcher, self.on_text, self.on_error = matcher, on_text, on_error
        self.blank = blank  # chowa chmurki na czas zrzutu, gdy system nie umie ich z niego wykluczyć
        self.stopped = threading.Event()

    def stop(self):
        self.stopped.set()

    @staticmethod
    def lines(result):
        found = []
        for box, text in zip(result.boxes if result.boxes is not None else [], result.txts or []):
            xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
            found.append((round(min(ys) / 12), min(xs), text, (min(xs), min(ys), max(xs), max(ys))))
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

    def run(self):
        try:
            import numpy as np
            from rapidocr import RapidOCR
            engine = RapidOCR()
            while not self.stopped.is_set():
                result = engine(np.asarray(self.grab().convert("RGB")))
                if not self.stopped.is_set():
                    self.on_text(self.matcher.translate(self.lines(result)))
                self.stopped.wait(INTERVAL)
        except Exception as error:  # błąd w wątku: pokazujemy go w oknie programu
            self.on_error(error)


class Bubbles:
    """Czerwone chmurki z tłumaczeniem, zawsze na wierzchu, przykrywające angielski tekst."""

    def __init__(self, root, family):
        self.root, self.family, self.pool, self.shown = root, family, [], []
        self.excluded = sys.platform == "win32"  # Windows: chmurki niewidoczne dla zrzutu ekranu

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
            user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x80000 | 0x20)  # kliknięcia przechodzą do gry
            if not user32.SetWindowDisplayAffinity(hwnd, 0x11):  # WDA_EXCLUDEFROMCAPTURE, Windows 10 2004+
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
            return  # ten sam dialog: nie przerysowujemy (bez migania)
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
        """Na czas zrzutu ekranu (gdy system nie wyklucza chmurek z obrazu)."""
        for win, _ in self.pool[:len(self.shown)]:
            if hidden:
                win.withdraw()
            else:
                win.deiconify()
                win.lift()
