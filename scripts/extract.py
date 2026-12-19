import argparse
from pathlib import Path

from common import locres
from common.data import EN_FIELDS, string_hash, write_csv


def main():
    parser = argparse.ArgumentParser(description="Game.locres -> data/en.csv")
    parser.add_argument("locres", type=Path)
    parser.add_argument("--out", type=Path, default=Path("data/en.csv"))
    args = parser.parse_args()
    rows = [
        {"hash": string_hash(ns, key, crc, text), "namespace": ns, "key": key, "source_crc": crc, "source": text}
        for ns, key, crc, text in locres.read(args.locres.read_bytes())
        if text.strip()
    ]
    write_csv(args.out, rows, EN_FIELDS)
    print(f"Zapisano {len(rows)} tekstów do {args.out}")


if __name__ == "__main__":
    main()
