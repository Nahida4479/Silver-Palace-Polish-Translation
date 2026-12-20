"""Recreate the bundled lookup from the local English export without touching game files."""
import gzip
import json
from pathlib import Path

from common.data import read_csv
from common.dialogue import index_rows


def main():
    rows = dict(index_rows(read_csv("data/en.csv")))
    if not rows:
        raise SystemExit("Brak lokalnego eksportu data/en.csv")
    raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
    Path("app/assets/ocr.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    print(f"Indeks OCR: {len(rows)} wpisów")


if __name__ == "__main__":
    main()
