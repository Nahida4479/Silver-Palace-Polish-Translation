import json
import urllib.error
import urllib.request

from common.data import from_xml, needs_translation, to_xml, tokens

BATCH = 50


class QuotaExceeded(Exception):
    pass


def _call(api_key, path, payload):
    base = "https://api-free.deepl.com/v2" if api_key.endswith(":fx") else "https://api.deepl.com/v2"
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"DeepL-Auth-Key {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 456:
            raise QuotaExceeded("Wyczerpany limit DeepL") from error
        raise


def translate(api_key, texts, glossary_id=""):
    result = list(texts)
    todo = [i for i, text in enumerate(texts) if needs_translation(text)]
    for start in range(0, len(todo), BATCH):
        chunk = todo[start:start + BATCH]
        payload = {
            "text": [to_xml(texts[i]) for i in chunk],
            "source_lang": "EN",
            "target_lang": "PL",
            "tag_handling": "xml",
            "ignore_tags": ["x"],
            "preserve_formatting": True,
        }
        if glossary_id:
            payload["glossary_id"] = glossary_id
        for i, item in zip(chunk, _call(api_key, "/translate", payload)["translations"]):
            text = from_xml(item["text"])
            result[i] = text if tokens(text) == tokens(texts[i]) else None
    return result


def create_glossary(api_key, name, pairs):
    entries = "\n".join(f"{en}\t{pl}" for en, pl in pairs)
    payload = {"name": name, "source_lang": "en", "target_lang": "pl", "entries": entries, "entries_format": "tsv"}
    return _call(api_key, "/glossaries", payload)["glossary_id"]
