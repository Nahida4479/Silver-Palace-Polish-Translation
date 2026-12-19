import json
import os

MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
PRICE_IN = float(os.environ.get("CLAUDE_PRICE_IN", "2.0"))
PRICE_OUT = float(os.environ.get("CLAUDE_PRICE_OUT", "10.0"))
MAX_TOKENS = 4096
BATCH_TEXTS = 25
BATCH_CHARS = 3000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

RULES = """Jesteś redaktorem polskiego tłumaczenia gry Silver Palace (wizualna powieść otome, fantasy).
Dostajesz listę pozycji: id, angielski oryginał (en) i robocze tłumaczenie maszynowe (draft). Popraw draft na naturalny, poprawny polski. Gdy draft jest pusty, przetłumacz oryginał sam.
Zasady:
- Nie tłumacz i nie odmieniaj imion postaci (np. Retros, Cinderella, Red Rose, Munin, Hugin, Alf, Ashley), nazw gier i materiałów (Sylveria, Sylverium) ani nazw miejsc. Zostaw je dokładnie jak w oryginale.
- Nie tłumacz niczego, co stoi w cudzysłowie. Zostaw ten fragment po angielsku, razem z cudzysłowem.
- Zachowaj bez zmian wszystkie znaczniki i zmienne: {...}, <...>, \\n, %s.
- Tłumacz spójnie: te same słowa i zwroty zawsze tak samo, zgodnie z glosariuszem i kontekstem gry.
- Gdy w zdaniu jest naprawdę trudne polskie słowo, dopisz po nim krótkie, naturalne wyjaśnienie w nawiasie, najwyżej 5-7 słów, np. "kamfora (substancja o zapachu podobnym do maści rozgrzewających)". Nie dodawaj wyjaśnień do prostych słów ani do nazw z gry.
- Zwróć każdą pozycję z tym samym id, tylko z gotowym tekstem, bez komentarzy."""

SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "pl": {"type": "string"}},
                "required": ["id", "pl"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


class Budget:
    def __init__(self, run_limit, month_limit, month_spent):
        self.run_limit = run_limit
        self.month_limit = month_limit
        self.month_spent = month_spent
        self.spent = 0.0

    def allows(self, cost):
        return self.spent + cost <= self.run_limit and self.month_spent + self.spent + cost <= self.month_limit

    def add(self, cost):
        self.spent += cost


def cost(input_tokens, output_tokens):
    return (input_tokens * PRICE_IN + output_tokens * PRICE_OUT) / 1_000_000


def worst_case(system, payload):
    return cost((len(system) + len(payload)) // 2 + 200, MAX_TOKENS)


def batches(items):
    batch, size = [], 0
    for item in items:
        length = len(item["en"]) + len(item["draft"])
        if batch and (len(batch) >= BATCH_TEXTS or size + length > BATCH_CHARS):
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += length
    if batch:
        yield batch


def system_prompt(context, glossary):
    text = RULES
    if context.strip():
        text += "\n\n" + context.strip()
    if glossary:
        text += "\n\nGlosariusz (en = pl):\n" + "\n".join(f"{en} = {pl}" for en, pl in glossary)
    return text


class Reviewer:
    def __init__(self, api_key, budget, context="", glossary=(), client=None):
        if client is None:
            import anthropic
            client = anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=180)
        self.client = client
        self.budget = budget
        self.system = system_prompt(context, glossary)
        self.fallbacks = True
        self.calls = 0
        self.covered = set()

    def ask(self, payload):
        request = dict(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=self.system,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": payload}],
        )
        if self.fallbacks:
            try:
                return self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **request)
            except Exception as error:
                if getattr(error, "status_code", None) != 400:
                    raise
                self.fallbacks = False
        return self.client.messages.create(**request)

    def review(self, items, max_chars=float("inf")):
        results, used = {}, 0
        self.covered = set()
        for batch in batches(items):
            used += sum(len(item["en"]) for item in batch)
            if used > max_chars:
                print("Claude: osiągnięty limit znaków na jedno uruchomienie", flush=True)
                break
            payload = json.dumps({"items": batch}, ensure_ascii=False)
            if not self.budget.allows(worst_case(self.system, payload)):
                print("Claude: osiągnięty limit kosztów", flush=True)
                break
            try:
                response = self.ask(payload)
            except Exception as error:
                print(f"Claude: {type(error).__name__}: {error}"[:300], flush=True)
                break
            self.calls += 1
            self.covered.update(item["id"] for item in batch)
            usage = response.usage
            self.budget.add(cost(usage.input_tokens + (getattr(usage, "cache_creation_input_tokens", 0) or 0), usage.output_tokens))
            if response.stop_reason != "end_turn":
                print(f"Claude: pominięto partię ({response.stop_reason})", flush=True)
                continue
            text = next((block.text for block in response.content if block.type == "text"), "")
            try:
                answer = json.loads(text)["items"]
            except (ValueError, KeyError, TypeError):
                continue
            wanted = {item["id"] for item in batch}
            for entry in answer:
                if isinstance(entry, dict) and entry.get("id") in wanted and isinstance(entry.get("pl"), str):
                    results[entry["id"]] = entry["pl"].strip()
        return results
