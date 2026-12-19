# Pliki TableData/Binary/Client/*.data: protobuf {1: schemat .proto (tekst), 2: tablica {1: element {1: ID, 2: TransInfo}}}


def varint(data, pos):
    result = shift = 0
    while True:
        if pos >= len(data) or shift > 63:
            raise ValueError("Uszkodzony plik .data")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, pos


def fields(data):
    pos = 0
    while pos < len(data):
        tag, pos = varint(data, pos)
        if tag & 7 == 0:
            value, pos = varint(data, pos)
        elif tag & 7 == 2:
            size, pos = varint(data, pos)
            if pos + size > len(data):
                raise ValueError("Uszkodzony plik .data")
            value, pos = data[pos:pos + size], pos + size
        else:
            raise ValueError(f"Nieobsługiwany typ pola protobuf: {tag & 7}")
        yield tag >> 3, value


def read(data):
    """bytes -> (schemat, [(ID, tekst albo None)])"""
    top = dict(fields(data))
    if not isinstance(top.get(1), bytes) or not isinstance(top.get(2), bytes):
        raise ValueError("To nie jest plik TableData .data")
    items = []
    for number, item in fields(top[2]):
        if number != 1 or not isinstance(item, bytes):
            raise ValueError("Uszkodzony plik .data")
        row = dict(fields(item))
        if not row.keys() <= {1, 2}:
            raise ValueError("Nieznany układ tabeli .data (gra zmieniła format?)")
        if not isinstance(row.get(1), int):
            raise ValueError("Wpis .data bez ID")
        text = row.get(2)
        items.append((row[1], None if text is None else text.decode("utf-8")))
    return top[1], items


def encode_varint(value):
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def blob(number, payload):
    return encode_varint(number << 3 | 2) + encode_varint(len(payload)) + payload


def write(schema, items):
    array = b"".join(
        blob(1, encode_varint(1 << 3) + encode_varint(id_) + (b"" if text is None else blob(2, text.encode("utf-8"))))
        for id_, text in items
    )
    return blob(1, schema) + blob(2, array)
