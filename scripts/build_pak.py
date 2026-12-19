import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from common import config, locres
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


def build(items, out_dir, repak):
    out_dir.mkdir(parents=True, exist_ok=True)
    pak = out_dir / config.PAK_NAME
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / config.LOCRES_PATH
        target.parent.mkdir(parents=True)
        target.write_bytes(locres.write(items))
        subprocess.run(
            [repak, "pack", "--version", config.PAK_VERSION, "--mount-point", config.MOUNT_POINT, "--quiet", tmp, str(pak)],
            check=True,
        )
    digest = hashlib.sha256(pak.read_bytes()).hexdigest()
    (out_dir / f"{config.PAK_NAME}.sha256").write_text(f"{digest}  {config.PAK_NAME}\n")
    return digest


def main():
    parser = argparse.ArgumentParser(description="pl.csv + overrides.csv -> Game.locres -> Spolszczenie_P.pak")
    parser.add_argument("--pl", type=Path, default=Path("data/pl.csv"))
    parser.add_argument("--overrides", type=Path, default=Path("data/overrides.csv"))
    parser.add_argument("--pending", type=Path, help="JSON z GET /v1/pending do dopisania do pl.csv")
    parser.add_argument("--version", type=int, help="numer wydania, zapisuje dist/ack.json")
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--repak", default=shutil.which("repak") or "repak")
    args = parser.parse_args()

    pl_rows, hashes = read_csv(args.pl), []
    if args.pending:
        pl_rows, hashes = merge(pl_rows, json.loads(args.pending.read_text(encoding="utf-8")).get("strings", []))
        write_csv(args.pl, pl_rows, PL_FIELDS)
    items = entries(pl_rows, read_csv(args.overrides))
    if not items:
        sys.exit("Brak tłumaczeń w pl.csv")
    digest = build(items, args.out, args.repak)
    print(f"{config.PAK_NAME}: {len(items)} tekstów, sha256 {digest}")
    if args.version:
        url = f"{config.RELEASE_PREFIX}v{args.version}/{config.PAK_NAME}"
        ack = {"hashes": hashes, "version": args.version, "sha256": digest, "url": url}
        (args.out / "ack.json").write_text(json.dumps(ack), encoding="utf-8")


if __name__ == "__main__":
    main()
