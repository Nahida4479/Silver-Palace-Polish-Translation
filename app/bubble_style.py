"""Appearance and live preview of the subtitle panel."""
import re
from functools import lru_cache

from PIL import Image, ImageColor, ImageDraw

DEFAULT = ("#240e1e", "#6a1830", "#240e1e")
GOLD = "#e3c181"
LIGHT = "#fff0bc"


def palette(value):
    if isinstance(value, (list, tuple)) and 1 <= len(value) <= 4 and all(
            isinstance(c, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", c) for c in value):
        return tuple(value)
    return DEFAULT


def foreground(colors):
    levels = [sum(a*b for a, b in zip(ImageColor.getrgb(c), (.213, .715, .0722))) for c in colors]
    return "#181119" if min(levels) > 145 else "#fffaf0"


@lru_cache(maxsize=6)
def frame(w, h, colors):
    stops = [ImageColor.getrgb(c) for c in colors]
    scale = 2
    foreground_for_strip = foreground(colors)
    strip = Image.new("RGB", (w, 1))
    for x in range(w):
        t = x * (len(stops) - 1) / max(1, w - 1)
        i = int(t)
        rgb = tuple(round(a + (b - a) * (t - i)) for a, b in zip(stops[i], stops[min(i+1, len(stops)-1)]))
        if foreground_for_strip == "#fffaf0":
            # Maintain contrast even for gradients that cross from dark to light.
            lum = sum(v * weight for v, weight in zip(rgb, (.213, .715, .0722)))
            if lum > 115:
                rgb = tuple(round(v * 115 / lum) for v in rgb)
        strip.putpixel((x, 0), rgb)
    image = strip.resize((w*scale, h*scale))
    draw = ImageDraw.Draw(image)
    def line(points, color, weight=1):
        draw.line([(round(x*scale), round(y*scale)) for x,y in points], fill=color, width=weight*scale)
    if h < 64 or w < 90:
        draw.rectangle((2, 2, w*scale-3, h*scale-3), outline=GOLD, width=scale)
        return image.resize((w,h), Image.Resampling.LANCZOS)
    for inset, color in [(1, "#76512b"), (3, GOLD), (6, "#b08c54")]:
        d = inset
        line([(d,d),(w-d-1,d),(w-d-1,h-d-1),(d,h-d-1),(d,d)], color)
    # Mirrored corner flourishes, inner rails and a central lozenge.
    for sy, y in ((1,0), (-1,h-1)):
        for sx, x in ((1,0), (-1,w-1)):
            def motif(points, color):
                line([(x+sx*u*.47,y+sy*v*.47) for u,v in points], color)
            motif([(3,19),(8,15),(10,9),(16,7),(23,3)], LIGHT)
            motif([(5,10),(10,5),(15,10),(10,15),(5,10)], GOLD)
            motif([(8,10),(10,8),(12,10),(10,12),(8,10)], LIGHT)
        c = w//2
        line([(c-17,y+3*sy),(c-7,y+6*sy),(c,y+6*sy),(c+7,y+6*sy),(c+17,y+3*sy)], GOLD)
        line([(c-4,y+5*sy),(c,y+2*sy),(c+4,y+5*sy),(c,y+6*sy),(c-4,y+5*sy)], LIGHT)
    return image.resize((w,h), Image.Resampling.LANCZOS)


def paint(canvas, width, height, colors):
    from PIL import ImageTk
    canvas.delete("ornament")
    canvas.ornament = ImageTk.PhotoImage(frame(width, height, colors), master=canvas)
    item = canvas.create_image(0, 0, image=canvas.ornament, anchor="nw", tags="ornament")
    canvas.tag_lower(item)


def settings(parent, bubbles):
    import tkinter as tk
    from tkinter import colorchooser, messagebox
    from app import core
    bg = "#20131c"
    dialog = tk.Toplevel(parent, bg=bg)
    dialog.title("Wygląd dymka")
    dialog.transient(parent)
    dialog.resizable(False, False)
    dialog.grab_set()
    colors = list(bubbles.colors)
    count = tk.IntVar(dialog, len(colors))
    colors.extend(("#44152c", "#90243c", "#4b2845", "#191529")[len(colors):])
    tk.Label(dialog, text="Wygląd dymka", font=(bubbles.family, 17, "bold"),
             fg=LIGHT, bg=bg).pack(pady=(20, 10))
    sample = tk.Canvas(dialog, width=440, height=96, highlightthickness=0, bg=bg)
    sample.pack(padx=22)
    tk.Label(dialog, text="Jeden kolor lub gradient od lewej do prawej", bg=bg, fg=LIGHT).pack(pady=(18,6))
    modes = tk.Frame(dialog, bg=bg)
    modes.pack()
    swatches = tk.Frame(dialog, bg=bg)
    swatches.pack(pady=14)
    buttons = []

    def refresh():
        selected = tuple(colors[:count.get()])
        sample.delete("all")
        paint(sample, 440, 96, selected)
        sample.create_text(220, 48, text="Każda tajemnica zostawia ślad.", width=396,
                           font=(bubbles.family, 13, "bold"), fill=foreground(selected))
        for i, button in enumerate(buttons):
            if i < count.get():
                button.configure(text=colors[i].upper(), bg=colors[i], activebackground=colors[i],
                                 fg=foreground([colors[i]]), activeforeground=foreground([colors[i]]))
                button.grid(row=0, column=i, padx=4)
            else:
                button.grid_remove()

    def choose(i):
        value = colorchooser.askcolor(colors[i], parent=dialog, title=f"Kolor {i+1}")[1]
        if value:
            colors[i] = value
            refresh()

    def reset():
        colors[:len(DEFAULT)] = DEFAULT
        count.set(len(DEFAULT))
        refresh()

    def save():
        selected = tuple(colors[:count.get()])
        try:
            core.update_state(bubble_colors=list(selected))
        except OSError as error:
            messagebox.showerror("Nie udało się zapisać ustawień", str(error), parent=dialog)
            return
        bubbles.apply_colors(selected)
        dialog.destroy()

    for i, title in enumerate(("Jednolity", "2 kolory", "3 kolory", "4 kolory")):
        tk.Radiobutton(modes, text=title, variable=count, value=i+1, command=refresh,
                       bg=bg, fg=LIGHT, selectcolor="#692335", activebackground=bg,
                       activeforeground=LIGHT).pack(side="left")
        buttons.append(tk.Button(swatches, command=lambda i=i: choose(i), width=8, pady=6))
    actions = tk.Frame(dialog, bg=bg)
    actions.pack(fill="x", padx=22, pady=(6,20))
    for label, fn, side in (("Domyślne", reset, "left"), ("Zapisz", save, "right"), ("Anuluj", dialog.destroy, "right")):
        tk.Button(actions, text=label, command=fn, bg="#90243c" if fn == save else "#432838",
                  fg=LIGHT, relief="flat", padx=12, pady=6).pack(side=side, padx=3)
    dialog.bind("<Escape>", lambda _: dialog.destroy())
    refresh()
