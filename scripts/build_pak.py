import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

from common import config, gamepak
from common.dialogue import index_rows
from common.data import HEX64, PL_FIELDS, read_csv, write_csv


def valid_row(row):
    return (
        isinstance(row, dict)
        and isinstance(row.get("hash"), str) and HEX64.fullmatch(row["hash"])
        and isinstance(row.get("namespace"), str) and len(row["namespace"]) <= config.MAX_ID_CHARS
        and isinstance(row.get("key"), str) and 0 < len(row["key"]) <= config.MAX_ID_CHARS
        and isinstance(row.get("source_crc"), int) and 0 <= row["source_crc"] <= 0xFFFFFFFF
        and isinstance(row.get("text"), str) and 0 < len(row["text"]) <= config.MAX_SOURCE_CHARS * 2
    )


def merge(pl_rows, pending):
    merged = {(r["namespace"], r["key"]): r for r in pl_rows}
    hashes = []
    for row in pending:
        if not valid_row(row):
            raise ValueError(f"Niepoprawny wpis z serwera: {row!r:.200}")
        merged[(row["namespace"], row["key"])] = {f: row[f] for f in PL_FIELDS}
        hashes.append(row["hash"])
    return list(merged.values()), hashes


def entries(pl_rows, overrides):
    fixes = {r["hash"]: r["text"] for r in overrides if r.get("text")}
    known = {r["hash"] for r in pl_rows}
    for missing in fixes.keys() - known:
        print(f"Uwaga: poprawka {missing} nie pasuje do żadnego wpisu w pl.csv", file=sys.stderr)
    return [(r["namespace"], r["key"], int(r["source_crc"]), fixes.get(r["hash"], r["text"])) for r in pl_rows]


def female_entries(pl_rows, female_rows):
    texts = {r["hash"]: r["text"] for r in female_rows if r.get("text")}
    known = {r["hash"]: r for r in pl_rows}
    for missing in texts.keys() - known.keys():
        print(f"Uwaga: wersja żeńska {missing} nie pasuje do żadnego wpisu w pl.csv", file=sys.stderr)
    return [(known[h]["namespace"], known[h]["key"], text) for h, text in texts.items() if h in known]


def build(items, out_dir, female=(), ocr=None):
    tables, variant = {}, {}
    for table, key, crc, text in items:
        tables.setdefault(table, {})[key] = [crc, text]
    for table, key, text in female:
        variant.setdefault(table, {})[key] = text
    bundle = {"tables": tables, "female": variant} if variant else {"tables": tables}
    if ocr:
        bundle["ocr"] = ocr
    data = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    gamepak.load_bundle(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / config.PAK_NAME).write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (out_dir / f"{config.PAK_NAME}.sha256").write_text(f"{digest}  {config.PAK_NAME}\n")
    return digest


def main():
    parser = argparse.ArgumentParser(description="pl.csv + overrides.csv -> paczka tłumaczeń (Spolszczenie.json)")
    parser.add_argument("--pl", type=Path, default=Path("data/pl.csv"))
    parser.add_argument("--overrides", type=Path, default=Path("data/overrides.csv"))
    parser.add_argument("--female", type=Path, default=Path("data/pl_kobieta.csv"), help="teksty dla żeńskiej postaci gracza (hash,text)")
    parser.add_argument("--pending", type=Path, help="JSON z GET /v1/pending do dopisania do pl.csv")
    parser.add_argument("--version", type=int, help="numer wydania, zapisuje dist/ack.json")
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--local", action="store_true", help="skopiuj paczkę do aplikacji na tym komputerze (test bez serwera)")
    args = parser.parse_args()

    pl_rows, hashes, review = read_csv(args.pl), [], []
    index_path = args.pl.with_name("ocr_updates.json")
    updates = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    if args.pending:
        pending = json.loads(args.pending.read_text(encoding="utf-8"))
        pl_rows, hashes = merge(pl_rows, pending.get("strings", []))
        additions = dict(index_rows(pending.get("strings", [])))
        if additions:
            updates.update(additions)
            index_path.write_text(json.dumps(updates, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        review = [h for h in pending.get("review", []) if isinstance(h, str) and HEX64.fullmatch(h)]
        write_csv(args.pl, pl_rows, PL_FIELDS)
    items = entries(pl_rows, read_csv(args.overrides))
    if not items:
        sys.exit("Brak tłumaczeń w pl.csv")
    digest = build(items, args.out, female_entries(pl_rows, read_csv(args.female)), updates)
    print(f"{config.PAK_NAME}: {len(items)} tekstów, sha256 {digest}")
    if args.local:
        from app import core
        shutil.copyfile(args.out / config.PAK_NAME, core.bundle_path())
        print(f"Skopiowano do {core.bundle_path()}: włącz napisy w aplikacji od nowa")
    if args.version:
        url = f"{config.RELEASE_PREFIX}v{args.version}/{config.PAK_NAME}"
        ack = {"hashes": hashes, "version": args.version, "sha256": digest, "url": url, "review": review}
        (args.out / "ack.json").write_text(json.dumps(ack), encoding="utf-8")


if __name__ == "__main__":
    from common.console import utf8_output
    utf8_output()
    main()
