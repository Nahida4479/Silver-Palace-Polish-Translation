import argparse
import sys
from pathlib import Path

from app import core
from common import gamepak
from common.data import EN_FIELDS, string_hash, write_csv


def main():
    parser = argparse.ArgumentParser(description="wszystkie angielskie teksty z paków gry -> data/en.csv")
    parser.add_argument("--game", type=Path, help="folder gry (domyślnie wykrywany automatycznie)")
    parser.add_argument("--out", type=Path, default=Path("data/en.csv"))
    args = parser.parse_args()
    root = args.game or core.find_game()[0]
    paks = core.paks_dir(root) if root else None
    if not paks:
        sys.exit("Nie znaleziono gry, podaj --game <folder gry>.")
    rows = []
    texts = gamepak.english_texts(paks, core.game_keys())
    # wszystkie teksty gry; kolejność do tłumaczenia ustala scripts.translate.story_first
    for table, id_ in sorted(texts, key=lambda k: (not k[0].startswith("c_scenario"), k)):
        text = texts[(table, id_)]
        crc = gamepak.source_crc(text)
        rows.append({"hash": string_hash(table, str(id_), crc, text), "namespace": table, "key": str(id_), "source_crc": crc, "source": text})
    write_csv(args.out, rows, EN_FIELDS)
    print(f"Zapisano {len(rows)} tekstów do {args.out} (wersja gry {core.game_build(paks)})")


if __name__ == "__main__":
    main()
