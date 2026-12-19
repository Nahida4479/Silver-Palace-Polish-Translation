import argparse
import os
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


def main():
    parser = argparse.ArgumentParser(description="Tłumaczy nowe teksty z en.csv przez DeepL i dopisuje do pl.csv")
    parser.add_argument("--en", type=Path, default=Path("data/en.csv"))
    parser.add_argument("--pl", type=Path, default=Path("data/pl.csv"))
    parser.add_argument("--glossary", type=Path, default=Path("data/glossary.csv"))
    parser.add_argument("--limit", type=int, default=20000, help="maks. liczba znaków w jednym uruchomieniu")
    parser.add_argument("--create-glossary", action="store_true")
    parser.add_argument("--import", dest="manual", type=Path, help="własne tłumaczenie bez DeepL: CSV z kolumnami hash i text")
    args = parser.parse_args()

    if args.manual:
        rows, added, bad = import_manual(read_csv(args.en), read_csv(args.pl), read_csv(args.manual))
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
    for row in read_csv(args.en):
        old = done.get((row["namespace"], row["key"]))
        if old and old["hash"] == row["hash"]:
            continue
        if chars + len(row["source"]) > args.limit:
            break
        todo.append(row)
        chars += len(row["source"])
    if not todo:
        return print("Brak nowych tekstów")

    results = deepl.translate(api_key, [r["source"] for r in todo], os.environ.get("DEEPL_GLOSSARY_ID", ""))
    review = 0
    for row, text in zip(todo, results):
        if text is None:
            review += 1
            print(f"DO SPRAWDZENIA {row['hash']}: {row['source']!r}", file=sys.stderr)
            continue
        done[(row["namespace"], row["key"])] = {**row, "text": text}
    write_csv(args.pl, done.values(), PL_FIELDS)
    print(f"Przetłumaczono {len(todo) - review}, do ręcznego sprawdzenia {review}, znaków {chars}")


if __name__ == "__main__":
    main()
