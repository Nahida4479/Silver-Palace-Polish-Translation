import argparse
import queue
import subprocess
import sys
import threading
import urllib.error
import webbrowser

from app import core, subtitles
from common import config, gamepak

DISCORD_URL = "https://discord.gg/9BDzgDbRa6"
DISCLAIMER = (
    "Nieoficjalne, fanowskie spolszczenie. Napisy są czytane z ekranu, program nie zmienia plików gry. "
    "Na serwer trafiają tylko teksty gry i numer jej wersji."
)


def friendly(error):
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return "Na serwerze nie ma jeszcze żadnej wersji tłumaczenia."
        if error.code == 429:
            return "Limit zapytań serwera. Poczekaj chwilę"
        return f"Serwer spolszczenia ma problem (kod {error.code}), spróbuj później."
    if isinstance(error, (urllib.error.URLError, ConnectionError, TimeoutError)):
        return "Brak połączenia z serwerem spolszczenia. Sprawdź internet i spróbuj później."
    if isinstance(error, PermissionError):
        return "Brak uprawnień do zapisu w folderze gry."
    if isinstance(error, subprocess.CalledProcessError):
        return "Nie udało się odczytać plików gry (pak może być zaszyfrowany)."
    if isinstance(error, (ValueError, FileNotFoundError)) and not getattr(error, "errno", None):
        return str(error)
    if isinstance(error, OSError):
        return f"Problem z plikami: {error.strerror or error}"
    return f"Nieoczekiwany problem: {error}"


def say(text):
    if sys.stderr:
        print(text, file=sys.stderr)


def game_paks():
    state = core.load_state()
    root, app_name = state.get("game_dir"), state.get("app_name", "")
    if not (root and core.paks_dir(root)):
        root, app_name = core.find_game()
        if not root:
            return None, None, ""
        state.update(game_dir=root, app_name=app_name)
        core.save_state(state)
    return core.paks_dir(root), root, app_name


def headless(wrap):
    try:
        core.sync(say)
    except Exception as error:
        say(f"Synchronizacja nieudana: {friendly(error)}")
    return subprocess.call(wrap) if wrap else 0


def gui():
    import tkinter as tk
    from tkinter import filedialog
    from tkinter import font as tkfont

    from PIL import ImageTk

    from app import theme
    from app.theme import rounded

    if core.IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass

    class App(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("Spolszczenie Silver Palace")
            self.geometry("980x720")
            self.minsize(820, 660)
            self.configure(bg=theme.color_at(0, 1))
            art = theme.character()
            if art:
                self.icon = ImageTk.PhotoImage(art.crop((330, 120, 550, 340)).resize((64, 64)))
                self.iconphoto(True, self.icon)
            family = tkfont.nametofont("TkDefaultFont").actual("family")
            font = self.font = lambda size, weight="normal": tkfont.Font(family=family, size=size, weight=weight)
            self.messages = queue.Queue()
            self.lock = threading.Lock()
            self.resize_job = None
            self.photo = None
            self.reader = None
            self.found = queue.Queue()
            self.reported = set()  # nieprzetłumaczone kwestie już zgłoszone w oknie
            self.blank_requests = queue.Queue()

            c = self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=theme.color_at(0, 1))
            c.pack(fill="both", expand=True)
            self.bg = c.create_image(0, 0, anchor="nw")
            self.heading = c.create_text(0, 0, anchor="nw", text="Spolszczenie", fill=theme.TEXT, font=font(30, "bold"))
            self.sub = c.create_text(0, 0, anchor="nw", text="Silver Palace", fill=theme.ACCENT, font=font(15))
            self.status = c.create_text(0, 0, anchor="nw", text="Szukam gry...", fill=theme.TEXT, font=font(14))
            self.buttons = [
                self.button(text, action, font(18, "bold"))
                for text, action in [
                    ("Uruchom grę", self.play),
                    ("Włącz napisy", self.toggle_subtitles),
                    ("Wyślij nowe teksty", lambda: self.run(self.do_submit)),
                    ("Wskaż folder gry", self.pick),
                ]
            ]
            self.bubbles = subtitles.Bubbles(self, family)
            self.box = tk.Text(
                self, bg=theme.LOG_BG, fg=theme.TEXT, relief="flat", wrap="word", font=font(11),
                highlightthickness=1, highlightbackground=theme.LOG_BORDER, highlightcolor=theme.LOG_BORDER,
                padx=10, pady=8, state="disabled", cursor="arrow",
            )
            self.box_item = c.create_window(0, 0, anchor="nw", window=self.box)
            self.note = c.create_text(0, 0, anchor="sw", text=DISCLAIMER, fill="#d9a3ad", font=font(9))
            link_font = font(13, "bold")
            link_font.configure(underline=True)
            self.link = c.create_text(0, 0, anchor="sw", text="Dołącz na Polski Discord gry Silver Palace", fill=theme.ACCENT, font=link_font, tags="discord")
            c.tag_bind("discord", "<Enter>", lambda _: (c.itemconfigure(self.link, fill=theme.TEXT), c.configure(cursor="hand2")))
            c.tag_bind("discord", "<Leave>", lambda _: (c.itemconfigure(self.link, fill=theme.ACCENT), c.configure(cursor="")))
            c.tag_bind("discord", "<ButtonRelease-1>", lambda _: webbrowser.open(DISCORD_URL))
            c.bind("<Configure>", self.on_resize)
            self.after(100, self.pump)
            self.after(300, lambda: self.run(self.startup))
            self.after(60_000, self.tick)

        def button(self, text, action, button_font):
            c = self.canvas
            tag = f"button{id(action)}"
            shape = c.create_polygon(0, 0, 0, 0, smooth=True, fill=theme.BUTTON, outline=theme.BUTTON_BORDER, width=2, tags=tag)
            label = c.create_text(0, 0, text=text, fill=theme.TEXT, font=button_font, tags=tag)
            c.tag_bind(tag, "<Enter>", lambda _: (c.itemconfigure(shape, fill=theme.BUTTON_HOVER), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _: (c.itemconfigure(shape, fill=theme.BUTTON), c.configure(cursor="")))
            c.tag_bind(tag, "<ButtonRelease-1>", lambda _: action())
            return shape, label

        def on_resize(self, event):
            if self.resize_job:
                self.after_cancel(self.resize_job)
            self.resize_job = self.after(60, lambda: self.layout(event.width, event.height))

        def layout(self, width, height):
            c = self.canvas
            self.photo = ImageTk.PhotoImage(theme.background(width, height))
            c.itemconfigure(self.bg, image=self.photo)
            left, right = 44, min(int(width * 0.56), 600)
            c.coords(self.heading, left, 34)
            c.coords(self.sub, left, 82)
            c.coords(self.status, left, 120)
            c.itemconfigure(self.status, width=right - left)
            y = 184
            for shape, label in self.buttons:
                c.coords(shape, *rounded(left, y, right, y + 58, 18))
                c.coords(label, (left + right) / 2, y + 29)
                y += 70
            c.coords(self.note, left, height - 14)
            c.itemconfigure(self.note, width=right - left)
            c.coords(self.link, left, c.bbox(self.note)[1] - 6)
            link_top = c.bbox(self.link)[1]
            c.coords(self.box_item, left, y + 4)
            c.itemconfigure(self.box_item, width=right - left, height=max(60, link_top - y - 14))

        def log(self, text):
            self.messages.put(text)

        def pump(self):
            while not self.messages.empty():
                text = self.messages.get()
                self.box.configure(state="normal")
                self.box.insert("end", text + "\n")
                self.box.configure(state="disabled")
                self.box.see("end")
                self.canvas.itemconfigure(self.status, text=text)
            found = None
            while not self.found.empty():
                found = self.found.get()
            if found is not None:
                found = found if self.reader else []
                self.bubbles.show([f for f in found if not f[0].startswith(subtitles.MISSING)])
                for text, _, _ in found:
                    if text.startswith(subtitles.MISSING) and text not in self.reported:
                        self.reported.add(text)
                        self.log(f"Rozpoznano kwestię, ale nie ma jeszcze tłumaczenia: {text[1:61]}...")
            while not self.blank_requests.empty():
                hidden, done = self.blank_requests.get()
                self.bubbles.blank(hidden)
                # kompozytor potrzebuje chwili, żeby chmurki zniknęły z ekranu przed zrzutem
                self.after(80, done.set) if hidden else done.set()
            self.canvas.itemconfigure(self.buttons[1][1], text="Wyłącz napisy" if self.reader else "Włącz napisy")
            self.after(50, self.pump)

        def run(self, job):
            if not self.lock.acquire(blocking=False):
                return self.log("Poczekaj, trwa poprzednia operacja...")

            def wrapper():
                try:
                    job()
                except Exception as error:
                    self.log(friendly(error))
                finally:
                    self.lock.release()

            threading.Thread(target=wrapper, daemon=True).start()

        def need_paks(self):
            paks, _, _ = game_paks()
            if not paks:
                raise FileNotFoundError("Nie znaleziono gry. Kliknij 'Wskaż folder gry'.")
            return paks

        def startup(self):
            paks = self.need_paks()
            self.log(f"Gra: {core.load_state().get('game_dir')}")
            core.remove_old_pak(paks)
            if not config.SERVER_URL:
                return self.log(f"Tryb lokalny: tłumaczenie z pliku {core.bundle_path()}")
            core.sync(self.log)
            if gamepak.repak_path():
                core.submit_missing(paks, self.log)

        def toggle_subtitles(self):
            if self.reader:
                self.reader.stop()
                self.reader = None
                self.bubbles.hide()
                return self.log("Napisy wyłączone.")

            def job():
                self.log("Przygotowuję napisy (czytam angielskie teksty fabuły z plików gry)...")
                matcher = subtitles.Matcher(core.subtitle_pairs(self.need_paks()))
                if not matcher.translated:
                    raise ValueError("Brak przetłumaczonych tekstów fabuły dla tej wersji gry.")
                self.reader = subtitles.Reader(matcher, self.found.put, self.subtitles_failed, self.blank)
                self.reader.start()
                self.log(f"Napisy włączone ({matcher.translated} przetłumaczonych kwestii z {len(matcher)}). Gra musi działać w oknie albo w oknie bez ramki.")

            self.run(job)

        def blank(self, hidden):
            """Wątek OCR: chowa chmurki na czas zrzutu, jeśli system nie wyklucza ich z obrazu."""
            if self.bubbles.excluded or not self.bubbles.shown:
                return
            done = threading.Event()
            self.blank_requests.put((hidden, done))
            done.wait(1)

        def subtitles_failed(self, error):
            self.reader = None
            self.found.put([])
            self.log(f"Napisy zatrzymane: {friendly(error)}")

        def do_submit(self):
            core.submit_missing(self.need_paks(), self.log)

        def periodic(self):
            paks = self.need_paks()
            if (core.poll(self.log) or core.due_sync()) and core.sync(self.log) and self.reader:
                self.reader.matcher = subtitles.Matcher(core.subtitle_pairs(paks))
            if core.load_state().get("unsent"):
                core.submit_missing(paks, self.log)

        def tick(self):
            if not self.lock.locked():
                self.run(self.periodic)
            self.after(60_000, self.tick)

        def play(self):
            def job():
                self.need_paks()
                try:
                    core.sync(self.log)
                except Exception as error:
                    self.log(f"Nie udało się sprawdzić aktualizacji. {friendly(error)}")
                state = core.load_state()
                self.log(core.launch(state["game_dir"], state.get("app_name", "")))

            self.run(job)

        def pick(self):
            folder = filedialog.askdirectory(title="Wskaż folder z grą Silver Palace")
            if not folder:
                return
            if not core.paks_dir(folder):
                return self.log("W tym folderze nie ma Content/Paks z plikami .pak.")
            state = core.load_state()
            state.update(game_dir=folder, app_name=state.get("app_name", ""))
            core.save_state(state)
            self.run(self.startup)

    App().mainloop()


def main():
    parser = argparse.ArgumentParser(prog="Spolszczenie", description="Spolszczenie Silver Palace")
    parser.add_argument("--sync", action="store_true", help="tylko synchronizacja, bez okna")
    parser.add_argument("--wrap", nargs=argparse.REMAINDER, help="pobierz tłumaczenie, potem uruchom podane polecenie (Steam/Heroic/Lutris); napisy włącza się w oknie programu")
    args = parser.parse_args()
    if args.sync or args.wrap:
        sys.exit(headless(args.wrap))
    gui()


if __name__ == "__main__":
    main()
