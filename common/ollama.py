import json
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from common.data import needs_translation, tokens

URL = os.environ.get("OLLAMA_URL", "http://localhost:11434") + "/api/chat"
NUM_CTX = 2048
PACK_TEXTS, PACK_CHARS = 8, 700
PROMPT = ("Jesteś tłumaczem gry wideo (wizualna powieść otome, fantasy). Przetłumacz tekst z angielskiego na naturalny polski. "
          "Zachowaj bez zmian wszystkie znaczniki, zmienne i nowe linie: {...}, <...>, {0}, \\n. "
          "NIE tłumacz i nie odmieniaj nazw własnych z gry, zostaw je w oryginale angielskim: imiona i przydomki postaci (np. Red Rose, Cinderella), "
          "miasta, krainy i inne miejsca (np. Sylveria), materiały i rudy (np. Sylverium), nazwy umiejętności, zaklęć, atrybutów i statystyk, "
          "przedmiotów, frakcji, organizacji, tytułów i wydarzeń. Jeśli nie wiesz, czy coś jest nazwą własną, zostaw to po angielsku. "
          "Pojedyncze słowa i krótkie nazwy w cudzysłowie (tytuły, motywy, hasła, np. \"voyaging\") traktuj jak nazwy własne: zostaw je po angielsku, razem z cudzysłowem; "
          "tłumacz tylko pełne zdania w cudzysłowie. "
          "Uważaj na brytyjskie słownictwo: Mummy, Mum, Mama = mama (nie tata); Daddy, Dad = tata. Zachowaj płeć osoby z tekstu, a gdy nie wynika z niego, "
          "unikaj form z rodzajem (np. zamiast \"obiecałeś\" napisz \"obiecywałeś/obiecałaś\" tylko jeśli się nie da inaczej; najlepiej zdanie bez czasownika w rodzaju). "
          "Tłumacz tylko zwykły tekst wokół nich. Zwróć wyłącznie tłumaczenie, bez komentarzy i bez dodawania cudzysłowów, których nie ma w oryginale.")
PACK_NOTE = (" Dostaniesz kilka osobnych tekstów, każdy zaczyna się od numeru w nawiasach, np. [1]. Przetłumacz każdy osobno i zwróć je z tymi samymi "
             "numerami w tej samej kolejności, nie łącz ich i nie pomijaj żadnego.")
MARK = re.compile(r"^\[(\d+)\][ \t]*", re.M)


def _chat(model, system, text):
    payload = {"model": model, "stream": False, "options": {"temperature": 0.2, "num_ctx": NUM_CTX, "num_predict": int(len(text) / 1.5) + 64},
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}]}
    request = urllib.request.Request(URL, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        answer = json.load(response)
    return "" if answer.get("done_reason") == "length" else answer["message"]["content"].strip()


def _parse_pack(answer, count):
    parts = MARK.split(answer)
    numbers, texts = parts[1::2], parts[2::2]
    return [t.strip("\n") for t in texts] if numbers == [str(i) for i in range(1, count + 1)] else []


def _packs(indexes, texts):
    pack, chars = [], 0
    for i in indexes:
        if pack and (len(pack) >= PACK_TEXTS or chars + len(texts[i]) > PACK_CHARS):
            yield pack
            pack, chars = [], 0
        pack.append(i)
        chars += len(texts[i])
    if pack:
        yield pack


def translate(model, texts, glossary=(), show=None, workers=1, context=""):
    system = PROMPT
    if context:
        system += "\n" + context
    if glossary:
        system += " Stałe tłumaczenia haseł:\n" + "\n".join(f"{en} = {pl}" for en, pl in glossary)
    result = list(texts)

    def good(text, out):
        return bool(out) and tokens(out) == tokens(text) and (len(text) < 20 or 0.3 * len(text) <= len(out) <= 3 * len(text))

    def single(i):
        for _ in range(2):
            out = _chat(model, system, texts[i])
            if good(texts[i], out):
                return out
        return None

    def work(pack):
        done = {}
        if len(pack) > 1:
            outs = _parse_pack(_chat(model, system + PACK_NOTE, "\n".join(f"[{n}] {texts[i]}" for n, i in enumerate(pack, 1))), len(pack))
            done = {i: out for i, out in zip(pack, outs) if good(texts[i], out)}
        for i in pack:
            result[i] = done[i] if i in done else single(i)
            if result[i] is not None and show:
                show(texts[i], result[i])

    todo = [i for i, text in enumerate(texts) if needs_translation(text)]
    pool = ThreadPoolExecutor(workers)
    try:
        list(pool.map(work, _packs(todo, texts)))
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown()
    return result
