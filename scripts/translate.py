import argparse
import os
import re
import sys
from pathlib import Path

from common import deepl
from common.data import PL_FIELDS, read_csv, tokens, write_csv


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
    """Kolejność tłumaczenia: fabuła rozdział po rozdziale, potem rozmowy z NPC."""
    return not row["namespace"].startswith("c_scenario"), row["namespace"], int(row["key"]) if row["key"].isdigit() else 0


def short_id(row):
    """Krótki identyfikator do pliku: hash (64 znaki) liczyłby się do limitu znaków tłumacza. c_scenario_chapter001_en/5 -> 001-5"""
    m = re.fullmatch(r"c_scenario_chapter(\d+)_en", row["namespace"])
    return f"{m[1] if m else row['namespace'][2:-3]}-{row['key']}"


def export(en_rows, pl_rows, max_chars, out):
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
    for old in out.glob("czesc_*"):
        old.unlink()
    for n, chunk in enumerate(filter(None, chunks), 1):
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
    parser.add_argument("--create-glossary", action="store_true")
    parser.add_argument("--import", dest="manual", type=Path, help="tłumaczenie bez API: .docx z --export (po DeepL) albo CSV z kolumnami hash i text")
    parser.add_argument("--export", type=int, nargs="?", const=90000, metavar="ZNAKI",
                        help="nieprzetłumaczone teksty -> pliki .docx w data/do_tlumaczenia, maks. ZNAKI na plik (domyślnie 90000)")
    args = parser.parse_args()

    if args.export:
        return export(read_csv(args.en), read_csv(args.pl), args.export, Path("data/do_tlumaczenia"))
    if args.manual:
        rows, added, bad = import_manual(read_csv(args.en), read_csv(args.pl), read_manual(args.manual, read_csv(args.en)))
        for h in bad:
            print(f"POMINIĘTO {h}: nieznany hash, pusty tekst albo zgubione placeholdery", file=sys.stderr)
        write_csv(args.pl, rows, PL_FIELDS)
        return print(f"Zaimportowano {added}, pominięto {len(bad)}")

    api_key = os.environ.get("DEEPL_API_KEY")
    if not api_key:
        sys.exit("Ustaw zmienną DEEPL_API_KEY")
    if args.create_glossary:
        return create_glossary(api_key, args.glossary)

    done = {(r["namespace"], r["key"]): r for r in read_csv(args.pl)}
    todo, chars = [], 0
    for row in sorted(read_csv(args.en), key=story_first):
        old = done.get((row["namespace"], row["key"]))
        if old and old["hash"] == row["hash"]:
            continue
        if chars + len(row["source"]) > args.limit:
            break
        todo.append(row)
        chars += len(row["source"])
    if not todo:
        return print("Brak nowych tekstów")

    translated = review = 0
    try:
        # porcjami z zapisem po każdej, żeby limit DeepL albo przerwanie nie kasowały gotowej pracy
        for start in range(0, len(todo), deepl.BATCH):
            batch = todo[start:start + deepl.BATCH]
            for row, text in zip(batch, deepl.translate(api_key, [r["source"] for r in batch], os.environ.get("DEEPL_GLOSSARY_ID", ""))):
                if text is None:
                    review += 1
                    print(f"DO SPRAWDZENIA {row['hash']}: {row['source']!r}", file=sys.stderr)
                    continue
                done[(row["namespace"], row["key"])] = {**row, "text": text}
                translated += 1
            write_csv(args.pl, done.values(), PL_FIELDS)
            print(f"\r{start + len(batch)}/{len(todo)} ({batch[-1]['namespace']})", end="", flush=True)
    except deepl.QuotaExceeded:
        print("\nWyczerpany miesięczny limit DeepL, zapisane do tego miejsca. Uruchom ponownie w nowym miesiącu.")
    print(f"\nPrzetłumaczono {translated}, do ręcznego sprawdzenia {review}")


if __name__ == "__main__":
    main()
