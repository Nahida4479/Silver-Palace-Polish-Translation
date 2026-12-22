import argparse
import itertools
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import webbrowser
from pathlib import Path

from app import core, ocr_device, subtitles, updater
from common import config, gamepak

DISCORD_URL = "https://discord.gg/9BDzgDbRa6"
APP_TITLE = "Silver Palace Polish Translation"
CHECK_MS = core.SYNC_EVERY * 1000
TOAST_MS = 5000
TOAST_LIMIT = 3
DISCLAIMER = (
    "Nieoficjalne, fanowskie tłumaczenie. Napisy są czytane z ekranu, program nie zmienia plików gry. "
    "Na serwer trafiają tylko teksty gry i numer jej wersji."
)


def friendly(error):
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return "Na serwerze nie ma jeszcze żadnej wersji tłumaczenia."
        if error.code == 429:
            return "Limit zapytań serwera. Poczekaj chwilę"
        return f"Serwer tłumaczenia ma problem (kod {error.code}), spróbuj później."
    if isinstance(error, (urllib.error.URLError, ConnectionError, TimeoutError)):
        return "Brak połączenia z serwerem tłumaczenia. Sprawdź internet i spróbuj później."
    if isinstance(error, PermissionError):
        return "Brak uprawnień do zapisu w folderze gry."
    if isinstance(error, subprocess.CalledProcessError):
        name = Path(error.cmd[0]).name if isinstance(error.cmd, (list, tuple)) else "program zewnętrzny"
        return f"Nie powiodło się uruchomienie polecenia {name} (kod {error.returncode})."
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
        core.update_state(game_dir=root, app_name=app_name)
    return core.paks_dir(root), root, app_name


def headless(wrap):
    try:
        core.sync(say)
    except Exception as error:
        say(f"Synchronizacja nieudana: {friendly(error)}")
    return subprocess.call(wrap) if wrap else 0


def short_path(path, keep=2):
    parts = Path(str(path)).parts
    return str(path) if len(parts) <= keep + 1 else str(Path("…", *parts[-keep:]))


def gui(auto_subtitles=True, probe=None):
    import tkinter as tk
    from tkinter import filedialog
    from tkinter import font as tkfont

    from PIL import ImageTk

    from app import theme, bubble_style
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
            if probe:
                self.withdraw()
            self.title(APP_TITLE)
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
            self.size = None
            self.photo = None
            self.reader = None
            self.enabled = auto_subtitles
            self.painted_enabled = None
            self.paks = None
            self.subtitle_request = 0
            self.subtitle_lock = threading.Lock()
            self.starting = True
            self.found = queue.Queue()
            self.blank_requests = queue.Queue()
            self.toasts = []
            self.toast_ids = itertools.count()
            self.toast_font = font(11)

            c = self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=theme.color_at(0, 1))
            c.pack(fill="both", expand=True)
            self.bg = c.create_image(0, 0, anchor="nw")
            self.heading = c.create_text(0, 0, anchor="nw", text=APP_TITLE, fill=theme.TEXT, font=font(26, "bold"))
            self.status = c.create_text(0, 0, anchor="nw", text="Szukam gry...", fill=theme.ACCENT, font=font(14))
            button_font = font(18, "bold")
            self.subtitles_button = self.button("Włącz napisy", self.toggle_subtitles, button_font, lambda: self.enabled)
            self.buttons = [
                self.subtitles_button,
                self.button("Wyślij nowe teksty", lambda: self.run(self.do_submit), button_font),
                self.button(self.player_text(), self.toggle_player, button_font),
                self.button("Wskaż folder gry", self.pick, button_font),
            ]
            self.player_button = self.buttons[2]
            self.portraits = {}
            for name in ("Hugin", "Munin"):
                portrait = theme.portrait(name)
                if portrait is not None:
                    self.portraits[name] = ImageTk.PhotoImage(portrait)
            self.player_icon = c.create_image(0, 0, image=self.portraits.get(self.player_text(), ""),
                                              tags=c.gettags(self.player_button["shape"]))
            c.itemconfigure(self.player_button["label"], anchor="w")
            self.bubbles = subtitles.Bubbles(self, family, core.load_state().get("bubble_colors"))
            self.style_button = self.button("Wygląd dymka", lambda: bubble_style.settings(self, self.bubbles), font(12, "bold"))
            self.ocr_button = self.button(self.ocr_text(), self.toggle_ocr, font(12, "bold"))
            self.note = c.create_text(0, 0, anchor="sw", text=DISCLAIMER, fill="#d9a3ad", font=font(9))
            link_font = font(13, "bold")
            link_font.configure(underline=True)
            self.link = c.create_text(0, 0, anchor="sw", text="Dołącz na Polski Discord gry Silver Palace", fill=theme.ACCENT, font=link_font, tags="discord")
            c.tag_bind("discord", "<Enter>", lambda _: (c.itemconfigure(self.link, fill=theme.TEXT), c.configure(cursor="hand2")))
            c.tag_bind("discord", "<Leave>", lambda _: (c.itemconfigure(self.link, fill=theme.ACCENT), c.configure(cursor="")))
            c.tag_bind("discord", "<ButtonRelease-1>", lambda _: webbrowser.open(DISCORD_URL))
            c.bind("<Configure>", self.on_resize)
            if probe:
                return
            self.after(100, self.pump)
            installed = updater.current()
            if updater.version(installed):
                self.title(f"{APP_TITLE} · {installed} · Opcje obok")
                self.after(3000, self.check_app_update)
            self.after_idle(lambda: self.run(self.startup))
            self.after(CHECK_MS, self.tick)

        def check_app_update(self):
            def check():
                updater.prepare(updater.current(), self.log, self.handoff)
                self.after(6 * 60 * 60 * 1000, self.check_app_update)

            threading.Thread(target=check, daemon=True).start()

        def handoff(self, target, staged, original):
            # Keep the staged file alive while Tk waits for an idle application.
            done = threading.Event()

            def apply():
                if self.lock.locked() or self.subtitle_lock.locked() or self.grab_current():
                    self.after(2000, apply)
                    return
                try:
                    if updater.install(target, staged, original, self.enabled):
                        self.destroy()
                    else:
                        self.log("Aktualizacja odłożona do kolejnego sprawdzenia.")
                except OSError:
                    self.log("Nie udało się podmienić aplikacji. Sprawdź uprawnienia do folderu.")
                finally:
                    done.set()

            self.after(0, apply)
            done.wait()

        def button(self, text, action, button_font, active=lambda: False):
            c = self.canvas
            tag = f"button{id(action)}"
            shape = c.create_polygon(0, 0, 0, 0, smooth=True, fill=theme.BUTTON, outline=theme.BUTTON_BORDER, width=2, tags=tag)
            label = c.create_text(0, 0, text=text, fill=theme.TEXT, font=button_font, tags=tag)
            item = {"shape": shape, "label": label, "active": active, "hover": False}

            def paint():
                on = item["active"]()
                fill = (theme.ON_HOVER if on else theme.BUTTON_HOVER) if item["hover"] else (theme.ON if on else theme.BUTTON)
                c.itemconfigure(shape, fill=fill, outline=theme.ON_BORDER if on else theme.BUTTON_BORDER)

            def hover(state):
                item["hover"] = state
                paint()
                c.configure(cursor="hand2" if state else "")

            item["paint"] = paint
            c.tag_bind(tag, "<Enter>", lambda _: hover(True))
            c.tag_bind(tag, "<Leave>", lambda _: hover(False))
            c.tag_bind(tag, "<ButtonRelease-1>", lambda _: action())
            return item

        def on_resize(self, event):
            if self.resize_job:
                self.after_cancel(self.resize_job)
            self.resize_job = self.after(60, lambda: self.layout(event.width, event.height))

        def layout(self, width, height):
            c = self.canvas
            if self.size != (width, height):
                self.size = (width, height)
                self.photo = ImageTk.PhotoImage(theme.background(width, height))
                c.itemconfigure(self.bg, image=self.photo)
            self.arrange()

        def arrange(self):
            if not self.size:
                return
            c = self.canvas
            width, height = self.size
            left, right = 44, min(int(width * 0.56), 600)
            c.coords(self.style_button["shape"], *rounded(width-216, 22, width-22, 65, 14))
            c.coords(self.style_button["label"], width-119, 43)
            c.coords(self.ocr_button["shape"], *rounded(width-216, 75, width-22, 118, 14))
            c.coords(self.ocr_button["label"], width-119, 96)
            c.coords(self.heading, left, 34)
            c.itemconfigure(self.heading, width=right - left)
            c.coords(self.status, left, c.bbox(self.heading)[3] + 12)
            c.itemconfigure(self.status, width=right - left)
            y = c.bbox(self.status)[3] + 28
            for item in self.buttons:
                c.coords(item["shape"], *rounded(left, y, right, y + 58, 18))
                center = (left + right) / 2
                if item is self.player_button:
                    c.coords(self.player_icon, center - 47, y + 29)
                    c.coords(item["label"], center - 12 if c.itemcget(self.player_icon, "image") else center - 40, y + 29)
                else:
                    c.coords(item["label"], center, y + 29)
                y += 70
            c.coords(self.note, left, height - 14)
            c.itemconfigure(self.note, width=right - left)
            c.coords(self.link, left, c.bbox(self.note)[1] - 6)
            self.column = (left, right, y, c.bbox(self.link)[1] - 12)
            self.draw_toasts()

        def draw_toasts(self):
            c = self.canvas
            c.delete("toast")
            if not getattr(self, "column", None):
                return
            left, right, top, bottom = self.column
            for toast_id, text in reversed(self.toasts):
                label = c.create_text(left + 14, bottom - 10, anchor="sw", text=text, width=right - left - 28,
                                      fill=theme.TEXT, font=self.toast_font, tags=("toast", f"toast{toast_id}"))
                x1, y1, x2, y2 = c.bbox(label)
                if y1 - 10 < top:
                    c.delete(label)
                    break
                box = c.create_polygon(*rounded(left, y1 - 10, right, y2 + 10, 14), smooth=True, fill=theme.TOAST_BG,
                                       outline=theme.TOAST_BORDER, width=1, tags=("toast", f"toast{toast_id}"))
                c.tag_raise(label, box)
                bottom = y1 - 18

        def toast(self, text):
            toast_id = next(self.toast_ids)
            self.toasts = (self.toasts + [(toast_id, text)])[-TOAST_LIMIT:]
            self.draw_toasts()
            self.after(TOAST_MS, lambda: self.drop_toast(toast_id))

        def drop_toast(self, toast_id):
            self.toasts = [t for t in self.toasts if t[0] != toast_id]
            self.draw_toasts()

        def log(self, text):
            self.messages.put(("toast", text))

        def set_status(self, text):
            self.messages.put(("status", text))

        def pump(self):
            while not self.messages.empty():
                kind, text = self.messages.get()
                if kind == "status":
                    self.canvas.itemconfigure(self.status, text=text)
                    self.arrange()
                else:
                    self.toast(text)
            found = None
            while not self.found.empty():
                owner, result = self.found.get()
                if owner is self.reader:
                    found = result
            self.bubbles.show_choices(self.reader.choices if self.reader else ())
            if found is subtitles.HIDE_NOW or (found is not None and not self.reader):
                self.bubbles.show([], at_once=True)
            elif found is not None:
                self.bubbles.show([f for f in found if not f[0][0].startswith(subtitles.MISSING)])
            self.bubbles.tick()
            while not self.blank_requests.empty():
                hidden, done = self.blank_requests.get()
                self.bubbles.blank(hidden)
                self.after(80, done.set) if hidden and (self.bubbles.shown or self.bubbles.choices) else done.set()
            if self.painted_enabled != self.enabled:
                self.painted_enabled = self.enabled
                self.canvas.itemconfigure(self.subtitles_button["label"], text="Wyłącz napisy" if self.enabled else "Włącz napisy")
                self.subtitles_button["paint"]()
            self.after(30 if self.reader else 50, self.pump)

        def run(self, job, quiet=False):
            if not self.lock.acquire(blocking=False):
                return None if quiet else self.log("Poczekaj, trwa poprzednia operacja...")

            def wrapper():
                try:
                    job()
                except Exception as error:
                    if not quiet:
                        self.log(friendly(error))
                finally:
                    self.lock.release()

            threading.Thread(target=wrapper, daemon=True).start()

        def need_paks(self):
            paks, _, _ = game_paks()
            if not paks:
                raise FileNotFoundError("Nie znaleziono gry. Kliknij „Wskaż folder gry”.")
            return paks

        def startup(self):
            try:
                try:
                    paks = game_paks()[0]
                except OSError:
                    paks = None
                self.paks = paks
                cached = core.bundle_path().is_file()
                if cached:
                    self.after(0, self.ready)
                if config.SERVER_URL:
                    if not cached and self.enabled:
                        self.set_status("Pobieram tłumaczenie do napisów…")
                    changed = core.sync(self.log)
                    if changed and cached:
                        self.after(0, self.prepare_subtitles)
                if not cached:
                    self.after(0, self.ready)
            except Exception:
                self.after(0, self.startup_failed)
                raise
            if paks and config.SERVER_URL and gamepak.repak_path():
                self.send_new(paks)

        def send_new(self, paks):
            try:
                core.submit_missing(paks, self.log, quiet=True)
            except core.SourceUnavailable:
                self.log("Nie udało się odczytać PAK. Pomijam wysyłanie nowych dialogów. Napisy korzystają z indeksu OCR.")

        def startup_failed(self):
            if self.starting:
                self.starting = self.enabled = False
                self.set_status("Sprawdź dostępność paczki tłumaczeń.")

        def ready(self):
            self.starting = False
            self.prepare_subtitles()

        def toggle_subtitles(self):
            self.enabled = not self.enabled
            self.subtitle_request += 1
            if not self.enabled:
                if self.reader:
                    self.reader.stop()
                    self.reader = None
                self.bubbles.hide()
                self.set_status("Napisy wyłączone.")
            elif self.starting:
                self.set_status("Przygotowuję napisy…")
            else:
                self.prepare_subtitles()

        def prepare_subtitles(self):
            if not self.enabled:
                return
            self.subtitle_request += 1
            request = self.subtitle_request
            if not self.reader:
                self.set_status("Przygotowuję napisy…")

            def job():
                with self.subtitle_lock:
                    if request != self.subtitle_request:
                        return
                    try:
                        choices, ids = [], []
                        pairs = core.subtitle_pairs(choices, ids)
                        matcher = subtitles.Matcher(pairs, core.female_player(), choices, ids)
                        if not matcher.translated:
                            raise ValueError("Brak przetłumaczonych tekstów fabuły dla tej wersji gry.")
                    except Exception as error:
                        self.after(0, self.finish_subtitles, request, None, error)
                    else:
                        self.after(0, self.finish_subtitles, request, matcher, None)

            threading.Thread(target=job, daemon=True).start()

        def finish_subtitles(self, request, matcher, error):
            if request != self.subtitle_request or not self.enabled:
                return
            if error:
                if not self.reader:
                    self.enabled = False
                    self.set_status("Nie udało się włączyć napisów.")
                return self.log(friendly(error))
            self.bubbles.choice_sources = frozenset(matcher.choices)
            self.bubbles.lengths = matcher.length
            if self.reader:
                self.reader.matcher = matcher
                self.reader.game.game_dir = self.paks.parent.parent if self.paks else None
                self.reader.retry_ocr.set()
            else:
                reader = subtitles.Reader(matcher, lambda result: self.found.put((reader, result)),
                                          lambda exc: self.after(0, self.subtitles_failed, reader, exc),
                                          self.blank, lambda: self.bubbles.excluded)
                if self.paks:
                    reader.game.game_dir = self.paks.parent.parent
                self.reader = reader
                reader.start()
            self.set_status(f"Napisy włączone ({matcher.translated} przetłumaczonych kwestii).")

        def blank(self, hidden):
            if self.bubbles.excluded and not self.bubbles.hidden:
                return
            done = threading.Event()
            self.blank_requests.put((hidden, done))
            return done.wait(1)

        def subtitles_failed(self, reader, error):
            if self.reader is not reader:
                return
            self.reader = None
            self.enabled = False
            self.bubbles.hide()
            self.set_status("Napisy zatrzymane.")
            self.log(f"Napisy zatrzymane: {friendly(error)}")

        def player_text(self):
            return "Munin" if core.female_player() else "Hugin"

        def toggle_player(self):
            if self.enabled:
                return self.log("Wyłącz napisy, aby zmienić postać. Ponowne włączenie odświeży tłumaczenia.")
            core.set_female_player(not core.female_player())
            name = self.player_text()
            self.canvas.itemconfigure(self.player_button["label"], text=name)
            self.canvas.itemconfigure(self.player_icon, image=self.portraits.get(name, ""))
            self.arrange()
            self.set_status(f"Wybrano {name}. Włącz napisy, aby wczytać tłumaczenia tej postaci.")

        def ocr_text(self):
            return "OCR: procesor" if ocr_device.forced() else "OCR: automatycznie"

        def toggle_ocr(self):
            ocr_device.set_force_cpu(not ocr_device.forced())
            self.canvas.itemconfigure(self.ocr_button["label"], text=self.ocr_text())
            if ocr_device.forced():
                self.set_status("OCR działa teraz tylko na procesorze.")
            else:
                self.set_status("OCR sam wybierze procesor albo kartę graficzną przy następnym włączeniu napisów.")

        def do_submit(self):
            core.submit_missing(self.need_paks(), self.log)

        def periodic(self):
            if (core.poll(self.log) or core.due_sync()) and core.sync(self.log, quiet=True):
                if self.reader:
                    self.after(0, self.prepare_subtitles)
            state = core.load_state()
            paks = self.paks
            if paks and gamepak.repak_path() and (state.get("unsent") or core.game_build(paks) != state.get("game_build")):
                self.send_new(paks)

        def tick(self):
            if not self.lock.locked():
                self.run(self.periodic, quiet=True)
            self.after(CHECK_MS, self.tick)

        def pick(self):
            folder = filedialog.askdirectory(title="Wskaż folder z grą Silver Palace")
            if not folder:
                return
            if not core.paks_dir(folder):
                return self.log("W tym folderze nie ma Content/Paks z plikami .pak.")
            core.update_state(game_dir=folder)
            self.log(f"Wybrano folder gry: {short_path(folder)}")
            self.run(self.startup)

    app = App()
    if probe:
        app.update_idletasks()
        app.destroy()
    else:
        app.mainloop()


def main():
    parser = argparse.ArgumentParser(prog="Spolszczenie", description=APP_TITLE)
    parser.add_argument("--sync", action="store_true", help="tylko synchronizacja, bez okna")
    parser.add_argument("--wrap", nargs=argparse.REMAINDER, help="pobierz tłumaczenie, potem uruchom podane polecenie (Steam/Heroic/Lutris); napisy włącza się w oknie programu")
    parser.add_argument("--auto-subtitles", action=argparse.BooleanOptionalAction, default=True, help="automatycznie włącz napisy (domyślnie włączone)")
    parser.add_argument("--probe-update", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe_update is not None:
        if not updater.version(args.probe_update) or args.probe_update != updater.current():
            sys.exit(2)
        return gui(False, args.probe_update)
    if args.sync or args.wrap:
        sys.exit(headless(args.wrap))
    gui(args.auto_subtitles)


if __name__ == "__main__":
    from common.console import utf8_output
    utf8_output()
    main()
