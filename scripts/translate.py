import argparse
import os
import re
import sys
import threading
import time
from pathlib import Path

from app import core
from common import deepl, ollama
from common.data import EN_FIELDS, PL_FIELDS, append_csv, read_csv, tokens, write_csv


def create_glossary(api_key, path):
    pairs = [(r["en"].strip(), r["pl"].strip()) for r in read_csv(path) if r.get("en", "").strip()]
    if any("\t" in en + pl or "\n" in en + pl or not pl for en, pl in pairs):
        sys.exit("glossary.csv: puste tłumaczenie albo tabulator/nowa linia w haśle")
    glossary_id = deepl.create_glossary(api_key, "Silver Palace", pairs)
    print(f"DEEPL_GLOSSARY_ID={glossary_id}")


def import_manual(en_rows, pl_rows, manual_rows):
    en = {r["hash"]: r for r in en_rows}
    done = {(r["namespace"], r["key"]): r for r in pl_rows}
    added, bad = 0, []
    for row in manual_rows:
        source, text = en.get(row.get("hash") or ""), row.get("text") or ""
        if not source or not text.strip() or tokens(text) != tokens(source["source"]):
            bad.append(row.get("hash") or "?")
            continue
        done[(source["namespace"], source["key"])] = {**source, "text": text}
        added += 1
    return list(done.values()), added, bad


def story_first(row):
    """Kolejność tłumaczenia: fabuła rozdział po rozdziale, potem rozmowy z NPC, potem reszta gry (menu, questy, przedmioty...)."""
    story = row["namespace"].startswith("c_scenario")
    return not story, not core.is_dialogue(row["namespace"], row["key"], row["source"]), row["namespace"], int(row["key"]) if row["key"].isdigit() else 0


def split_parts(en_rows, pl_rows, n):
    """Nieprzetłumaczone teksty -> n list o podobnej liczbie znaków (unikalnych), w kolejności story_first.
    Wszystkie wiersze z tym samym angielskim tekstem trafiają do jednej części, żeby DeepL nie płacił za nie dwa razy."""
    done = {(r["namespace"], r["key"]): r["hash"] for r in pl_rows}
    known = {r["source"] for r in en_rows if done.get((r["namespace"], r["key"])) == r["hash"]}
    groups = {}
    for row in sorted(en_rows, key=story_first):
        if done.get((row["namespace"], row["key"])) != row["hash"] and row["source"] not in known:
            groups.setdefault(row["source"], []).append(row)
    budget = sum(map(len, groups)) / n
    parts, chars = [[]], 0
    for source, rows in groups.items():
        if chars >= budget and len(parts) < n:
            parts.append([])
            chars = 0
        parts[-1].extend(rows)
        chars += len(source)
    return parts


def eta(started, done, total, now=None):
    """'minęło 0:12:03, zostało ok. 3:41:00, koniec ok. 23:14' (tempo liczone z dotychczasowej pracy)."""
    now = now or time.time()
    elapsed = now - started
    left = elapsed / done * (total - done) if done else 0
    clock = lambda sec: f"{int(sec // 3600)}:{int(sec % 3600 // 60):02}:{int(sec % 60):02}"
    return f"minęło {clock(elapsed)}, zostało ok. {clock(left)}, koniec ok. {time.strftime('%H:%M', time.localtime(now + left))}"


def short_id(row):
    """Krótki identyfikator do pliku: hash (64 znaki) liczyłby się do limitu znaków tłumacza. c_scenario_chapter001_en/5 -> 001-5"""
    m = re.fullmatch(r"c_scenario_chapter(\d+)_en", row["namespace"])
    return f"{m[1] if m else row['namespace'][2:-3]}-{row['key']}"


def export(en_rows, pl_rows, max_chars, out, txt=False):
    """Nieprzetłumaczone teksty -> czesc_N.docx (tabela: id, tekst) do tłumaczenia dokumentów. Fabuła pierwsza."""
    import docx
    done = {(r["namespace"], r["key"]): r["hash"] for r in pl_rows}
    todo = [r for r in en_rows if done.get((r["namespace"], r["key"])) != r["hash"]]
    todo.sort(key=story_first)
    chunks, chars = [[]], 0
    for row in todo:
        size = len(row["source"]) + len(short_id(row))
        if chunks[-1] and chars + size > max_chars:
            chunks.append([])
            chars = 0
        chunks[-1].append(row)
        chars += size
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("czesc_*"):  # stare pliki (docx i txt)
        old.unlink()
    for n, chunk in enumerate(filter(None, chunks), 1):
        if txt:  # blok: linia #id#, potem tekst (może mieć kilka linii), pusta linia
            name = out / f"czesc_{n:02}.txt"
            name.write_text("".join(f"#{short_id(r)}#\n{r['source']}\n\n" for r in chunk), encoding="utf-8")
            print(f"{name}: {len(chunk)} tekstów, {sum(len(r['source']) for r in chunk)} znaków")
            continue
        document = docx.Document()
        table = document.add_table(rows=len(chunk), cols=2)
        table.style = "Table Grid"
        for cells, row in zip((r.cells for r in table.rows), chunk):
            cells[0].text, cells[1].text = short_id(row), row["source"]
        name = out / f"czesc_{n:02}.docx"
        document.save(name)
        print(f"{name}: {len(chunk)} tekstów, {sum(len(r['source']) for r in chunk)} znaków")


def read_manual(path, en_rows):
    """CSV (hash, text) albo przetłumaczony .docx z --export: tabela, kolumna 1 = id, 2 = tekst.
    shortcut: id wskazuje wiersz po tabeli i ID, nie po treści; jeśli angielski tekst zmienił się między eksportem
    a importem, tłumaczenie trafi do nowego tekstu (sprawdzane są tylko znaczniki)."""
    if path.suffix.lower() == ".txt":
        by_id = {short_id(r): r["hash"] for r in en_rows}
        rows = []
        for code, text in re.findall(r"^#\s*([\w-]+)\s*#[ \t]*\n(.*?)(?=^#\s*[\w-]+\s*#|\Z)", path.read_text(encoding="utf-8"), re.S | re.M):
            rows.append({"hash": by_id.get(code, code), "text": text.strip("\n") if code in by_id else ""})
        return rows
    if path.suffix.lower() != ".docx":
        return read_csv(path)
    import docx
    by_id = {short_id(r): r["hash"] for r in en_rows}
    rows = []
    for table in docx.Document(path).tables:
        for row in table.rows:
            cells = row.cells
            code = cells[0].text.strip() if len(cells) >= 2 else ""
            if code in by_id:
                rows.append({"hash": by_id[code], "text": cells[1].text})
            elif code:
                rows.append({"hash": code, "text": ""})  # nieznany id: import_manual go zgłosi
    return rows


def main():
    parser = argparse.ArgumentParser(description="Tłumaczy nowe teksty z en.csv przez DeepL i dopisuje do pl.csv")
    parser.add_argument("--en", type=Path, default=Path("data/en.csv"))
    parser.add_argument("--pl", type=Path, default=Path("data/pl.csv"))
    parser.add_argument("--glossary", type=Path, default=Path("data/glossary.csv"))
    parser.add_argument("--limit", type=int, default=500000, help="maks. liczba znaków w jednym uruchomieniu (domyślnie miesięczny limit DeepL API Free)")
    parser.add_argument("--ollama", metavar="MODEL", help="tłumacz lokalnie przez Ollamę (np. SpeakLeash/bielik-11b-v2.3-instruct:Q5_K_M): bez klucza i bez limitu znaków")
    parser.add_argument("--workers", type=int, default=1, help="z --ollama: ile tekstów naraz (ustaw też OLLAMA_NUM_PARALLEL na tyle samo)")
    parser.add_argument("--context", type=Path, default=Path("data/kontekst.txt"), help="z --ollama: fakty o świecie gry dopisywane do promptu (postacie, rodzaje)")
    parser.add_argument("--split", type=int, metavar="N", help="nieprzetłumaczone teksty -> N plików CSV w data/czesci (po jednym na klucz DeepL); każdy tłumaczysz: --en data/czesci/czesc_K.csv")
    parser.add_argument("--dialogue-only", action="store_true", help="tylko dialogi (fabuła i rozmowy NPC); resztę gry zostaw na później")
    parser.add_argument("--out", type=Path, help="zapisuj tylko nowe tłumaczenia do tego pliku (np. data/Przetłumaczone/dialogi.csv); gotowe z --pl są pomijane, ale nie zmieniane")
    parser.add_argument("--create-glossary", action="store_true")
    parser.add_argument("--import", dest="manual", type=Path, help="tłumaczenie bez API: .docx z --export (po DeepL) albo CSV z kolumnami hash i text")
    parser.add_argument("--export", type=int, nargs="?", const=90000, metavar="ZNAKI",
                        help="nieprzetłumaczone teksty -> pliki .docx w data/do_tlumaczenia, maks. ZNAKI na plik (domyślnie 90000)")
    parser.add_argument("--txt", action="store_true", help="z --export: pliki .txt zamiast .docx")
    args = parser.parse_args()

    if args.export:
        return export(read_csv(args.en), read_csv(args.pl), args.export, Path("data/do_tlumaczenia"), args.txt)
    if args.split:
        out = Path("data/czesci")
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("czesc_*.csv"):
            old.unlink()
        for k, rows in enumerate(split_parts(read_csv(args.en), read_csv(args.pl), args.split), 1):
            write_csv(out / f"czesc_{k}.csv", rows, EN_FIELDS)
            print(f"{out}/czesc_{k}.csv: {len(rows)} wierszy, {sum(len(r) for r in {r['source']: 0 for r in rows})} znaków unikalnych")
        return
    if args.manual:
        rows, added, bad = import_manual(read_csv(args.en), read_csv(args.pl), read_manual(args.manual, read_csv(args.en)))
        for h in bad:
            print(f"POMINIĘTO {h}: nieznany hash, pusty tekst albo zgubione placeholdery", file=sys.stderr)
        write_csv(args.pl, rows, PL_FIELDS)
        return print(f"Zaimportowano {added}, pominięto {len(bad)}")

    api_key = os.environ.get("DEEPL_API_KEY")
    if not api_key and not args.ollama:
        sys.exit("Ustaw zmienną DEEPL_API_KEY albo użyj --ollama MODEL")
    if args.create_glossary:
        return create_glossary(api_key, args.glossary)

    done = {(r["namespace"], r["key"]): r for r in read_csv(args.pl)}
    base = set(done)  # co było w --pl na starcie; z --out do pliku trafia tylko reszta
    if args.out and args.out.is_file():
        done.update({(r["namespace"], r["key"]): r for r in read_csv(args.out)})  # wznowienie przerwanej pracy

    def save():
        # z --out tylko nowe wiersze (te, których nie było w --pl na starcie)
        write_csv(args.out or args.pl, [r for k, r in done.items() if not args.out or k not in base], PL_FIELDS)

    en_rows = read_csv(args.en)

    def show(en, pl):
        print(f"\nEN: {en}\nPL: {pl}", flush=True)

    if args.ollama:
        pairs = [(r["en"].strip(), r["pl"].strip()) for r in read_csv(args.glossary) if r.get("en", "").strip() and r.get("pl", "").strip()]
        translate_batch = lambda texts: ollama.translate(args.ollama, texts, pairs, on_translated, args.workers, context)
        context = args.context.read_text(encoding="utf-8") if args.context.is_file() else ""
        args.limit = float("inf")
    else:
        translate_batch = lambda texts: deepl.translate(api_key, texts, os.environ.get("DEEPL_GLOSSARY_ID", ""))

    lock = threading.Lock()

    def on_translated(en, pl):
        """Ollama: każde tłumaczenie od razu na ekran i na koniec pliku, żeby awaria nie kasowała pracy."""
        show(en, pl)
        with lock:
            rows = []
            for twin in twins.get(en, []):
                old = done.get((twin["namespace"], twin["key"]))
                if not old or old["hash"] != twin["hash"]:
                    done[(twin["namespace"], twin["key"])] = row = {**twin, "text": pl}
                    rows.append(row)
            append_csv(args.out or args.pl, rows, PL_FIELDS)

    def is_done(row):
        old = done.get((row["namespace"], row["key"]))
        return old and old["hash"] == row["hash"]

    # ten sam angielski tekst bywa w kilku tabelach (rozdział i rozmowa z NPC): do DeepL idzie raz
    twins, known = {}, {}
    for row in en_rows:
        twins.setdefault(row["source"], []).append(row)
        if is_done(row):
            known[row["source"]] = done[(row["namespace"], row["key"])]["text"]
    todo, queued, chars, reused = [], set(), 0, 0
    for row in sorted(en_rows, key=story_first):
        if is_done(row):
            continue
        if row["source"] in known:
            done[(row["namespace"], row["key"])] = {**row, "text": known[row["source"]]}
            reused += 1
            continue
        if row["source"] in queued:
            continue
        if chars + len(row["source"]) > args.limit:
            break
        queued.add(row["source"])
        todo.append(row)
        chars += len(row["source"])
    if reused:
        save()
    if not todo:
        return print(f"Brak nowych tekstów (z gotowych tłumaczeń: {reused})")

    translated = review = 0
    started = time.time()
    try:
        # porcjami z zapisem po każdej, żeby limit DeepL albo przerwanie nie kasowały gotowej pracy
        for start in range(0, len(todo), 16 * args.workers if args.ollama else deepl.BATCH):
            batch = todo[start:start + (16 * args.workers if args.ollama else deepl.BATCH)]
            for row, text in zip(batch, translate_batch([r["source"] for r in batch])):
                if text is None:
                    review += 1
                    print(f"DO SPRAWDZENIA {row['hash']}: {row['source']!r}", file=sys.stderr)
                    continue
                for twin in twins.get(row["source"], [row]):
                    old = done.get((twin["namespace"], twin["key"]))
                    if not old or old["hash"] != twin["hash"]:
                        done[(twin["namespace"], twin["key"])] = {**twin, "text": text}
                translated += 1
                if not args.ollama:  # ollama pokazuje każdy tekst od razu po przetłumaczeniu
                    show(row["source"], text)
            if not args.ollama:  # ollama zapisuje na bieżąco (on_translated)
                save()
            print(f"--- {start + len(batch)}/{len(todo)} ({batch[-1]['namespace']}) zapisano. {eta(started, start + len(batch), len(todo))}", flush=True)
    except deepl.QuotaExceeded:
        print("\nWyczerpany miesięczny limit DeepL, zapisane do tego miejsca. Uruchom ponownie w nowym miesiącu.")
    finally:
        if args.ollama:
            save()  # porządkuje plik: bez powtórzeń, posortowany
    print(f"\nPrzetłumaczono {translated}, z gotowych tłumaczeń {reused}, do ręcznego sprawdzenia {review}")


if __name__ == "__main__":
    main()
