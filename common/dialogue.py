import re

DIALOGUE_GROUPS = {"1145", "1530", "1531", "1533", "1540", "1560", "1570", "1580", "1590", "1750", "1751", "1752",
                   "1840", "1890", "1911", "1954", "1955", "1956", "1958", *map(str, range(7501, 7531))}


def is_dialogue(table, id_, text):
    if table.startswith("c_scenario"):
        return True
    if table != "c_en" or str(id_)[:4] not in DIALOGUE_GROUPS:
        return False
    plain = re.sub(r"\{(Second)?Player\w*\}(\|(gender)?\([^()]*\))?|<(Second)?PlayerName>", "X", text).strip()
    return not re.search(r"[<>{}]", plain) and bool(plain) and plain[-1:] in ".!?…—~\"'’”)"


VARIANT = re.compile(r'<InputTypeOnly Type="Keyboard">(.*?)</InputTypeOnly>', re.S)
GENDER = re.compile(r"\{(\w*)\}\s*\|\s*(?:gender|płeć)?\s*\(([^()]*)\)", re.I)
GENDER_TAG = re.compile(r"<Gender\s+M=\{([^{}]*)\}\s+F=\{([^{}]*)\}>")
TAG = re.compile(r"<[^<>]*>")
SPEAKER = re.compile(r"[^:|]{1,30}\|[^:|]{1,40}:\s*")
PLACEHOLDER = re.compile(r"\{[^{}]*\}")


def clean(text, female=False):
    variant = VARIANT.search(text)
    text = variant.group(1) if variant else text

    def pick(match):
        options = [option.strip() for option in match.group(2).split(",")]
        return options[min(int(female != ("Second" in match.group(1))), len(options) - 1)]

    text = GENDER_TAG.sub(lambda m: m.group(2 if female else 1), GENDER.sub(pick, text))
    text = PLACEHOLDER.sub("…", TAG.sub("", text)).strip()
    if re.fullmatch(r"\S(\s+\S)+", text) and re.search(r"\S {2}\S", text):
        text = " ".join("".join(word.split()) for word in re.split(r"\s{3,}", text))
    return re.sub(r"\s+", " ", text)


def key(text):
    return re.sub(r"[\W_]+", "", text.lower()) or text.strip()



def index_rows(rows):
    for row in rows:
        source = row.get("source")
        if not source or not is_dialogue(row["namespace"], row["key"], source):
            continue
        def normalized(female):
            text = clean(source, female)
            return " ".join(re.findall(r"[^\W_]+", text.lower())) or text
        male, female = normalized(False), normalized(True)
        if male:
            yield row["namespace"] + ":" + row["key"], [int(row["source_crc"]), male] + ([female] if female != male else [])
