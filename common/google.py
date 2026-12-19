import re
import time

from common.data import TOKEN, needs_translation, tokens

REQUEST_CHARS = 4500
PACK_TEXTS = 40
QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”|„[^”\n]*”')
SLOT = re.compile(r"\[\[\s*(\d+)\s*\]\]")


class Blocked(Exception):
    pass


def load_names(path):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return sorted({line.strip() for line in lines if line.strip()}, key=len, reverse=True)


def protector(names):
    parts = [QUOTED.pattern, TOKEN.pattern] + [rf"(?<!\w){re.escape(name)}(?!\w)" for name in names]
    return re.compile("|".join(parts))


def mask(text, pattern):
    kept = []

    def keep(match):
        kept.append(match.group())
        return f"[[{len(kept) - 1}]]"

    return pattern.sub(keep, text), kept


def unmask(text, kept):
    seen = []

    def put(match):
        index = int(match.group(1))
        if index >= len(kept):
            raise ValueError
        seen.append(index)
        return kept[index]

    try:
        out = SLOT.sub(put, text)
    except ValueError:
        return None
    return out if sorted(seen) == list(range(len(kept))) else None


def protected_kept(source, out, pattern):
    return all(part in out for part in pattern.findall(source))


def default_send():
    from deep_translator import GoogleTranslator
    translator = GoogleTranslator(source="en", target="pl")
    return translator.translate


class Google:
    def __init__(self, names=(), send=None, delay=1.0, retries=5, backoff=5.0, sleep=time.sleep):
        self.pattern = protector(names)
        self.send = send
        self.delay = delay
        self.retries = retries
        self.backoff = backoff
        self.sleep = sleep
        self.requests = 0
        self.blocked = False

    def call(self, payload):
        if self.send is None:
            self.send = default_send()
        wait = self.backoff
        for attempt in range(self.retries):
            if self.requests:
                self.sleep(self.delay)
            self.requests += 1
            try:
                out = self.send(payload)
                if isinstance(out, str) and out.strip():
                    return out
            except Exception as error:
                print(f"Google: {type(error).__name__}: {error}"[:300], flush=True)
            if attempt + 1 < self.retries:
                self.sleep(wait)
                wait = min(wait * 2, 120)
        raise Blocked("Google nie odpowiada albo zablokował zapytania")

    def packs(self, masked):
        pack, size = [], 0
        for i, text in masked:
            if pack and (len(pack) >= PACK_TEXTS or size + len(text) + 1 > REQUEST_CHARS):
                yield pack
                pack, size = [], 0
            pack.append((i, text))
            size += len(text) + 1
        if pack:
            yield pack

    def translate(self, texts, max_chars=float("inf")):
        result = [None] * len(texts)
        masked, kept, used = [], {}, 0
        for i, text in enumerate(texts):
            plain, slots = mask(text, self.pattern)
            if not needs_translation(SLOT.sub("", plain)):
                result[i] = text
                continue
            if used + len(plain) > max_chars:
                break
            used += len(plain)
            kept[i] = slots
            masked.append((i, plain))
        try:
            for pack in self.packs(masked):
                outs = self.call("\n".join(text for _, text in pack)).split("\n") if len(pack) > 1 else None
                if outs is None or len(outs) != len(pack):
                    outs = [self.call(text) for _, text in pack]
                for (i, _), out in zip(pack, outs):
                    text = unmask(out.strip(), kept[i])
                    result[i] = text if text is not None and tokens(text) == tokens(texts[i]) else ""
        except Blocked:
            self.blocked = True
        return result
