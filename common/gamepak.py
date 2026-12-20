import json
import re
import shutil
import subprocess
import sys
import zlib
from pathlib import Path

from common import config, tabledata

TEXT_PAK = re.compile(r"pakchunk\d+-(English(Chapter\d+)?Text|BaseTableData|Base-Ini)-WindowsClient(_\d+_P)?\.pak")
TABLE_SUFFIX = "_en.data"


def source_crc(text):
    return zlib.crc32(text.encode("utf-8"))


def repak_path():
    name = "repak.exe" if sys.platform == "win32" else "repak"
    for base in [getattr(sys, "_MEIPASS", ""), Path(sys.executable).parent, Path(__file__).resolve().parent.parent / "tools"]:
        candidate = Path(base) / name
        if base and candidate.is_file():
            return str(candidate)
    return shutil.which("repak")


def repak(*args, key=""):
    exe = repak_path()
    if not exe:
        raise FileNotFoundError("Brak programu repak")
    command = [exe, *(["--aes-key", key] if key else []), *map(str, args)]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.run(command, capture_output=True, timeout=300, check=True, creationflags=flags).stdout


def text_paks(paks):
    paks = Path(paks)
    saved = paks.parent.parent / "Saved"
    found = [*sorted(paks.glob("*.pak")), *(sorted(saved.rglob("*.pak")) if saved.is_dir() else [])]
    return [p for p in found if TEXT_PAK.fullmatch(p.name)]


def read_pak(pak, keys, suffix=TABLE_SUFFIX):
    for key in ["", *keys]:
        try:
            listing = [line.strip() for line in repak("list", pak, key=key).decode("utf-8", "replace").splitlines()]
            return {path: repak("get", pak, path, key=key) for path in listing if path.endswith(suffix)}
        except subprocess.CalledProcessError:
            continue
    raise ValueError(f"Brak klucza AES do {Path(pak).name} (po aktualizacji gry klucze mogą jeszcze nie być dostępne).")


def english_texts(paks, keys):
    def order(pak):
        patch = re.search(r"_(\d+)_P\.pak$", pak.name)
        return (int(patch.group(1)) if patch else -1, pak.stat().st_mtime)
    rows = {}
    for pak in sorted(text_paks(paks), key=order):
        for table, id_, text in english_rows(read_pak(pak, keys)):
            rows[(table, id_)] = text
    return rows


def english_rows(files):
    for path, data in files.items():
        name = path.rsplit("/", 1)[-1]
        if name.endswith(TABLE_SUFFIX):
            for id_, text in tabledata.read(data)[1]:
                if text:
                    yield name.removesuffix(".data"), id_, text


def valid_table(name, table):
    return isinstance(name, str) and re.fullmatch(r"c_[a-z0-9_]{1,80}", name) and isinstance(table, dict)


def load_bundle(data, female=False, ocr_index=None):
    bundle = json.loads(data)
    tables = bundle.get("tables") if isinstance(bundle, dict) else None
    if not isinstance(tables, dict):
        raise ValueError("Niepoprawna paczka tłumaczenia")
    for name, table in tables.items():
        if not valid_table(name, table):
            raise ValueError("Niepoprawna paczka tłumaczenia")
        for id_, entry in table.items():
            if not (id_.isdigit() and isinstance(entry, list) and len(entry) == 2
                    and isinstance(entry[0], int) and isinstance(entry[1], str) and len(entry[1]) <= config.MAX_SOURCE_CHARS * 2):
                raise ValueError("Niepoprawna paczka tłumaczenia")
    ocr = bundle.get("ocr", {})
    if not isinstance(ocr, dict):
        raise ValueError("Niepoprawny indeks OCR")
    for ident, record in ocr.items():
        if not (re.fullmatch(r"c_[a-z0-9_]{1,80}:[0-9]+", ident) and isinstance(record, list)
                and len(record) in (2, 3) and isinstance(record[0], int)
                and all(isinstance(t, str) and 0 < len(t) <= config.MAX_SOURCE_CHARS * 2 for t in record[1:])):
            raise ValueError("Niepoprawny wpis OCR")
    variant = bundle.get("female", {})
    if not isinstance(variant, dict):
        raise ValueError("Niepoprawna paczka tłumaczenia")
    for name, table in variant.items():
        if not valid_table(name, table) or name not in tables:
            raise ValueError("Niepoprawna paczka tłumaczenia")
        for id_, text in table.items():
            if not (id_ in tables[name] and isinstance(text, str) and 0 < len(text) <= config.MAX_SOURCE_CHARS * 2):
                raise ValueError("Niepoprawna paczka tłumaczenia")
    if ocr_index is not None:
        ocr_index.update(ocr)
    if not female:
        return tables
    return {name: {id_: [entry[0], variant.get(name, {}).get(id_, entry[1])] for id_, entry in table.items()} for name, table in tables.items()}
