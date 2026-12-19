import csv
import hashlib
import html
import re
from pathlib import Path

PL_FIELDS = ["hash", "namespace", "key", "source_crc", "text"]
EN_FIELDS = ["hash", "namespace", "key", "source_crc", "source"]
HEX64 = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(r"\{[^{}]*\}|<[^<>]*>|\\[nrt]|\r?\n|%[sdif]")


def string_hash(namespace, key, crc, source):
    raw = "\0".join([namespace, key, str(crc), source]).encode("utf-8", errors="surrogatepass")
    return hashlib.sha256(raw).hexdigest()


def read_csv(path):
    path = Path(path)
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r.get("namespace", ""), r.get("key", ""), r["hash"])))
    tmp.replace(path)


def append_csv(path, rows, fields):
    """Dopisuje wiersze na koniec pliku (nagłówek tylko do nowego/pustego). Przy powtórzonym kluczu liczy się ostatni wiersz."""
    path = Path(path)
    new = not path.is_file() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if new:
            writer.writeheader()
        writer.writerows(rows)
        f.flush()


def tokens(text):
    return sorted(TOKEN.findall(text))


def needs_translation(text):
    return bool(re.search(r"[A-Za-z]", TOKEN.sub("", text)))


def to_xml(text):
    parts, last = [], 0
    for match in TOKEN.finditer(text):
        parts.append(html.escape(text[last:match.start()], quote=False))
        parts.append("<x>" + html.escape(match.group(), quote=False) + "</x>")
        last = match.end()
    parts.append(html.escape(text[last:], quote=False))
    return "".join(parts)


def from_xml(xml):
    return html.unescape(re.sub(r"</?x>", "", xml))
