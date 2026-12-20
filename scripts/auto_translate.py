import argparse
import json
import os
import sys
import time
from pathlib import Path

from common import config, deepl
from common.dialogue import is_dialogue
from common.claude_review import Budget, Reviewer
from common.data import HEX64, read_csv, tokens
from common.google import Google, load_names, protected_kept

MAX_TEXT = config.MAX_SOURCE_CHARS * 2


def valid_source(row):
    return (
        isinstance(row, dict)
        and isinstance(row.get("hash"), str) and HEX64.fullmatch(row["hash"])
        and isinstance(row.get("namespace"), str) and len(row["namespace"]) <= config.MAX_ID_CHARS
        and isinstance(row.get("key"), str) and 0 < len(row["key"]) <= config.MAX_ID_CHARS
        and isinstance(row.get("source_crc"), int) and 0 <= row["source_crc"] <= 0xFFFFFFFF
        and isinstance(row.get("source"), str) and 0 < len(row["source"]) <= config.MAX_SOURCE_CHARS
    )


def good(source, text, pattern):
    return (
        bool(text)
        and len(text) <= min(MAX_TEXT, len(source) * 3 + 80)
        and tokens(text) == tokens(source)
        and protected_kept(source, text, pattern)
    )


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def env_float(name, default):
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return float(default)


def main():
    parser = argparse.ArgumentParser(description="Tłumaczy nowe teksty z serwera: Google Translate, potem sprawdzenie przez Claude")
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--pending", type=Path, required=True)
    parser.add_argument("--pl", type=Path, default=Path("data/pl.csv"))
    parser.add_argument("--names", type=Path, default=Path("data/nazwy.txt"))
    parser.add_argument("--context", type=Path, default=Path("data/kontekst.txt"))
    parser.add_argument("--glossary", type=Path, default=Path("data/glossary.csv"))
    parser.add_argument("--usage", type=Path, default=Path("data/claude_usage.json"))
    args = parser.parse_args()

    pending = load_json(args.pending, {"strings": []})
    strings = pending.get("strings", []) if isinstance(pending, dict) else []
    taken = {row.get("hash") for row in strings if isinstance(row, dict)}
    ready = [row for row in load_json(args.ready, {}).get("strings", []) if valid_source(row) and row["hash"] not in taken
             and is_dialogue(row["namespace"], row["key"], row["source"])]
    ready = ready[:max(0, config.MAX_RELEASE - len(strings))]
    if not ready:
        print("Brak nowych tekstów do tłumaczenia")
        return

    existing = {row["hash"]: row["text"] for row in read_csv(args.pl) if row.get("text")}
    added, todo = [], []
    for row in ready:
        if row["hash"] in existing:
            added.append({**row, "text": existing[row["hash"]]})
        else:
            todo.append(row)

    sources = list(dict.fromkeys(row["source"] for row in todo))
    google = Google(load_names(args.names), delay=env_float("GOOGLE_DELAY", 1.0))
    drafts = google.translate(sources, max_chars=env_float("GOOGLE_MAX_CHARS", 200000))
    if google.blocked:
        print("Google zablokował zapytania, reszta poczeka na następne uruchomienie", flush=True)
    deepl_key = os.environ.get("DEEPL_API_KEY", "")
    if deepl_key and google.blocked:
        rest = [i for i, draft in enumerate(drafts) if draft is None]
        try:
            for i, text in zip(rest, deepl.translate(deepl_key, [sources[i] for i in rest], os.environ.get("DEEPL_GLOSSARY_ID", ""))):
                drafts[i] = text or ""
        except Exception as error:
            print(f"DeepL: {type(error).__name__}", flush=True)

    attempted = [i for i, draft in enumerate(drafts) if draft is not None]
    final = {i: drafts[i] for i in attempted if good(sources[i], drafts[i], google.pattern)}

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    usage = load_json(args.usage, {})
    usage = usage if isinstance(usage, dict) else {}
    month = time.strftime("%Y-%m", time.gmtime())
    reviewer = None
    if api_key and attempted:
        budget = Budget(env_float("REVIEW_MAX_USD_RUN", 0.5), env_float("REVIEW_MAX_USD_MONTH", 5), float(usage.get(month, 0)))
        glossary = [(r["en"].strip(), r["pl"].strip()) for r in read_csv(args.glossary) if r.get("en", "").strip() and r.get("pl", "").strip()]
        context = args.context.read_text(encoding="utf-8") if args.context.is_file() else ""
        reviewer = Reviewer(api_key, budget, context, glossary)
        items = [{"id": i, "en": sources[i], "draft": drafts[i] or ""} for i in attempted]
        for i, text in reviewer.review(items, env_float("REVIEW_MAX_CHARS", 60000)).items():
            if good(sources[i], text, google.pattern):
                final[i] = text
        usage[month] = round(float(usage.get(month, 0)) + budget.spent, 4)
        args.usage.write_text(json.dumps(usage, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Claude: {reviewer.calls} zapytań, koszt ok. ${budget.spent:.3f}, w tym miesiącu ${usage[month]:.2f}")
    else:
        print("Brak ANTHROPIC_API_KEY: zostaje samo tłumaczenie Google")

    translated = {sources[i]: text for i, text in final.items()}
    checked = reviewer.covered if reviewer else set(attempted)
    failed = {sources[i] for i in attempted if i not in final and i in checked}
    review = []
    for row in todo:
        if row["source"] in translated:
            added.append({**row, "text": translated[row["source"]]})
        elif row["source"] in failed:
            review.append(row["hash"])
    fields = ("hash", "namespace", "key", "source_crc", "text", "source")
    pending = {"strings": strings + [{f: row[f] for f in fields} for row in added], "review": review}
    args.pending.write_text(json.dumps(pending, ensure_ascii=False), encoding="utf-8")
    left = len(ready) - len(added) - len(review)
    print(f"Nowe teksty: {len(ready)}, przetłumaczone: {len(added)}, do ręcznego sprawdzenia: {len(review)}, na następny raz: {left}")


if __name__ == "__main__":
    from common.console import utf8_output
    utf8_output()
    sys.exit(main())
