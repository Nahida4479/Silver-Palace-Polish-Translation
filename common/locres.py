import struct

MAGIC = struct.pack("<4I", 0x7574140E, 0xFC034A67, 0x9D90154A, 0x1B7F37C3)
COMPACT = 1
LATEST = 3


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def raw(self, size):
        if size < 0 or self.pos + size > len(self.data):
            raise ValueError("Uszkodzony plik .locres")
        chunk = self.data[self.pos:self.pos + size]
        self.pos += size
        return chunk

    def num(self, fmt):
        return struct.unpack(fmt, self.raw(struct.calcsize(fmt)))[0]

    def string(self):
        length = self.num("<i")
        if length == 0:
            return ""
        if length > 0:
            return self.raw(length)[:-1].decode("latin-1")
        return self.raw(-length * 2)[:-2].decode("utf-16-le", errors="replace")


def read(data):
    r = Reader(data)
    version = 0
    if data[:16] == MAGIC:
        r.pos = 16
        version = r.num("<B")
    if version > LATEST:
        raise ValueError(f"Nieobsługiwana wersja .locres: {version}")
    strings = []
    if version >= COMPACT:
        offset = r.num("<q")
        if offset != -1:
            back, r.pos = r.pos, offset
            for _ in range(r.num("<i")):
                strings.append(r.string())
                if version >= 2:
                    r.num("<i")
            r.pos = back
    if version >= 2:
        r.num("<I")
    entries = []
    for _ in range(r.num("<I")):
        if version >= 2:
            r.num("<I")
        namespace = r.string()
        for _ in range(r.num("<I")):
            if version >= 2:
                r.num("<I")
            key = r.string()
            crc = r.num("<I")
            if version >= COMPACT:
                index = r.num("<i")
                if not 0 <= index < len(strings):
                    raise ValueError("Uszkodzony plik .locres")
                text = strings[index]
            else:
                text = r.string()
            entries.append((namespace, key, crc, text))
    return entries


def fstring(text):
    if not text:
        return struct.pack("<i", 0)
    if text.isascii():
        raw = text.encode("ascii") + b"\0"
        return struct.pack("<i", len(raw)) + raw
    raw = text.encode("utf-16-le", errors="surrogatepass") + b"\0\0"
    return struct.pack("<i", -(len(raw) // 2)) + raw


def write(entries):
    strings, index, tree = [], {}, {}
    for namespace, key, crc, text in entries:
        if text not in index:
            index[text] = len(strings)
            strings.append(text)
        tree.setdefault(namespace, {})[key] = (crc, index[text])
    body = bytearray(struct.pack("<I", len(tree)))
    for namespace, keys in tree.items():
        body += fstring(namespace) + struct.pack("<I", len(keys))
        for key, (crc, idx) in keys.items():
            body += fstring(key) + struct.pack("<Ii", crc, idx)
    offset = len(MAGIC) + 1 + 8 + len(body)
    table = struct.pack("<i", len(strings)) + b"".join(fstring(s) for s in strings)
    return MAGIC + bytes([COMPACT]) + struct.pack("<q", offset) + bytes(body) + table
