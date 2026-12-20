import hmac
import json
import logging
import os
import threading
import time
import urllib.request
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from common import config, deepl
from common.dialogue import is_dialogue
from common.data import string_hash
from server import db


def secret(name):
    value = os.environ.get(name, "")
    if len(value) < 32:
        raise RuntimeError(f"Zmienna {name} musi mieć co najmniej 32 znaki")
    return value


ACTIONS_SECRET = secret("ACTIONS_SECRET")
IP_SALT = secret("IP_SALT")
DEEPL_KEY = os.environ.get("DEEPL_API_KEY", "")
GLOSSARY_ID = os.environ.get("DEEPL_GLOSSARY_ID", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
MIN_REPORTERS = int(os.environ.get("MIN_REPORTERS", "3"))
DAILY_CHARS = int(os.environ.get("DAILY_CHAR_LIMIT", "15000"))
MAX_QUEUED = int(os.environ.get("MAX_QUEUED", "50000"))
WORKER_INTERVAL = int(os.environ.get("WORKER_INTERVAL", "300"))
DISPATCH_INTERVAL = int(os.environ.get("DISPATCH_INTERVAL", "1800"))
RATE_LIMIT = int(os.environ.get("RATE_LIMIT_PER_MIN", "30"))
SUBMIT_COOLDOWN = int(os.environ.get("SUBMIT_COOLDOWN", "30"))
TRUST_CF = os.environ.get("TRUST_CF_HEADER", "1") == "1"
MAX_BODY = config.MAX_BODY
PUBLIC = {"/v1/manifest", "/v1/submit", "/v1/status"}

log = logging.getLogger("spolszczenie")
Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Line(BaseModel):
    hash: Hex
    namespace: Annotated[str, StringConstraints(max_length=config.MAX_ID_CHARS)]
    key: Annotated[str, StringConstraints(min_length=1, max_length=config.MAX_ID_CHARS)]
    source_crc: Annotated[int, Field(ge=0, le=0xFFFFFFFF)]
    source: Annotated[str, StringConstraints(min_length=1, max_length=config.MAX_SOURCE_CHARS)]


class Submit(BaseModel):
    game_build: Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z._-]{1,64}$")]
    strings: Annotated[list[Line], Field(max_length=config.MAX_BATCH)]


class Hashes(BaseModel):
    hashes: Annotated[list[Hex], Field(max_length=config.MAX_STATUS)]


class Ack(BaseModel):
    hashes: Annotated[list[Hex], Field(max_length=config.MAX_RELEASE)]
    version: Annotated[int, Field(ge=1)]
    sha256: Hex
    url: Annotated[str, StringConstraints(max_length=512)]
    review: Annotated[list[Hex], Field(max_length=config.MAX_RELEASE)] = []


hits = defaultdict(deque)
last_submit = {}
hits_lock = threading.Lock()
stop = threading.Event()


def client_ip(request):
    if TRUST_CF and request.headers.get("cf-connecting-ip"):
        return request.headers["cf-connecting-ip"]
    return request.client.host if request.client else "unknown"


def limited(ip):
    now = time.monotonic()
    with hits_lock:
        if len(hits) > 10000:
            for old in [k for k, q in hits.items() if not q or now - q[-1] > 60]:
                del hits[old]
        queue = hits[ip]
        while queue and now - queue[0] > 60:
            queue.popleft()
        if len(queue) >= RATE_LIMIT:
            return True
        queue.append(now)
    return False


def cooling(ip):
    now = time.monotonic()
    with hits_lock:
        if now - last_submit.get(ip, -SUBMIT_COOLDOWN) < SUBMIT_COOLDOWN:
            return True
        if len(last_submit) > 10000:
            for old in [k for k, t in last_submit.items() if now - t >= SUBMIT_COOLDOWN]:
                del last_submit[old]
        last_submit[ip] = now
    return False


def require_secret(authorization: str = Header("")):
    if not hmac.compare_digest(authorization.encode(), f"Bearer {ACTIONS_SECRET}".encode()):
        raise HTTPException(401, "Brak dostępu")


def translate_ready():
    if not DEEPL_KEY:
        return
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with db.connect() as con:
        row = con.execute("SELECT chars FROM usage WHERE day = ?", (day,)).fetchone()
        used = row["chars"] if row else 0
        rows = con.execute("SELECT hash, source FROM strings WHERE status = 'ready' ORDER BY created LIMIT 200").fetchall()
    batch, chars = [], 0
    for row in rows:
        if used + chars + len(row["source"]) > DAILY_CHARS:
            break
        batch.append(row)
        chars += len(row["source"])
    if not batch:
        return
    try:
        results = deepl.translate(DEEPL_KEY, [r["source"] for r in batch], GLOSSARY_ID)
    except deepl.QuotaExceeded:
        chars = DAILY_CHARS
        results = None
    now = time.time()
    with db.connect() as con:
        con.execute(
            "INSERT INTO usage (day, chars) VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET chars = chars + excluded.chars",
            (day, chars),
        )
        for row, text in zip(batch, results or []):
            con.execute(
                "UPDATE strings SET status = ?, text = ?, origin = 'deepl', updated = ? WHERE hash = ? AND status = 'ready'",
                ("translated" if text else "review", text, now, row["hash"]),
            )
    log.info("DeepL: %d tekstów, %d znaków", len(batch), chars)


def dispatch_if_needed():
    if not GITHUB_TOKEN:
        return
    with db.connect() as con:
        waiting = con.execute("SELECT 1 FROM strings WHERE status IN ('translated', 'ready') LIMIT 1").fetchone()
        last = float(db.get_meta(con, "last_dispatch", "0"))
    if not waiting or time.time() - last < DISPATCH_INTERVAL:
        return
    request = urllib.request.Request(
        f"https://api.github.com/repos/{config.REPO}/dispatches",
        data=json.dumps({"event_type": "new-translations"}).encode(),
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="POST",
    )
    urllib.request.urlopen(request, timeout=30).close()
    with db.connect() as con:
        db.set_meta(con, "last_dispatch", str(time.time()))
    log.info("Wysłano repository_dispatch")


def work_once():
    translate_ready()
    dispatch_if_needed()


def worker():
    while not stop.wait(WORKER_INTERVAL):
        try:
            work_once()
        except Exception:
            log.exception("Błąd w pracy w tle")


@asynccontextmanager
async def lifespan(_):
    db.init()
    # Do not let old UI entries occupy the front of the translation queue.
    with db.connect() as con:
        con.create_function("dialogue", 3, is_dialogue)
        con.execute("""UPDATE strings SET status='ignored'
                       WHERE status IN ('queued','ready','translated')
                       AND NOT dialogue(namespace, key, source)""")
    stop.clear()
    threading.Thread(target=worker, daemon=True).start()
    yield
    stop.set()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "POST":
        length = request.headers.get("content-length", "")
        if not length.isdigit() or int(length) > MAX_BODY:
            return JSONResponse({"detail": "Za duże lub nieokreślone żądanie"}, status_code=413)
    if request.url.path in PUBLIC and limited(client_ip(request)):
        return JSONResponse({"detail": "Za dużo zapytań"}, status_code=429)
    return await call_next(request)


@app.get("/v1/manifest")
def manifest():
    with db.connect() as con:
        value = db.get_meta(con, "manifest")
    if not value:
        raise HTTPException(404, "Brak wydania")
    return json.loads(value)


@app.post("/v1/submit")
def submit(body: Submit, request: Request):
    if cooling(client_ip(request)):
        raise HTTPException(429, f"Odczekaj {SUBMIT_COOLDOWN} s", headers={"Retry-After": str(SUBMIT_COOLDOWN)})
    for line in body.strings:
        if string_hash(line.namespace, line.key, line.source_crc, line.source) != line.hash:
            raise HTTPException(400, "Niepoprawny hash")
    reporter = hmac.new(IP_SALT.encode(), client_ip(request).encode(), "sha256").hexdigest()[:32]
    now, known, queued = time.time(), 0, 0
    retry = []
    with db.connect() as con:
        con.execute("BEGIN IMMEDIATE")
        room = MAX_QUEUED - con.execute("SELECT COUNT(*) FROM strings WHERE status = 'queued'").fetchone()[0]
        for line in body.strings:
            if not is_dialogue(line.namespace, line.key, line.source):
                continue
            row = con.execute("SELECT status FROM strings WHERE hash = ?", (line.hash,)).fetchone()
            if row is None:
                if room <= 0:
                    retry.append(line.hash)
                    continue
                room -= 1
                con.execute(
                    "INSERT INTO strings (hash, namespace, key, source_crc, source, game_build, created, updated) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (line.hash, line.namespace, line.key, line.source_crc, line.source, body.game_build, now, now),
                )
                status = "queued"
            else:
                status = row["status"]
            if status in ("translated", "released"):
                known += 1
                continue
            queued += 1
            if status == "queued":
                con.execute("INSERT OR IGNORE INTO reports (hash, reporter) VALUES (?, ?)", (line.hash, reporter))
                count = con.execute("SELECT COUNT(*) FROM reports WHERE hash = ?", (line.hash,)).fetchone()[0]
                if count >= MIN_REPORTERS:
                    con.execute("UPDATE strings SET status = 'ready', updated = ? WHERE hash = ?", (now, line.hash))
    result = {"accepted": queued + known, "known": known, "queued": queued}
    if retry:
        result["retry"] = retry
    return result


@app.post("/v1/status")
def status(body: Hashes):
    if not body.hashes:
        return {}
    marks = ",".join("?" * len(body.hashes))
    with db.connect() as con:
        found = dict(con.execute(f"SELECT hash, status FROM strings WHERE hash IN ({marks})", body.hashes).fetchall())
    result = {}
    for h in body.hashes:
        state = found.get(h)
        result[h] = "translated" if state == "released" else "unknown" if state in (None, "rejected") else "pending"
    return result


@app.get("/v1/pending", dependencies=[Depends(require_secret)])
def pending():
    with db.connect() as con:
        rows = con.execute(
            "SELECT hash, namespace, key, source_crc, text, source FROM strings WHERE status = 'translated' ORDER BY updated LIMIT ?",
            (config.MAX_RELEASE,),
        ).fetchall()
    return {"strings": [dict(r) for r in rows]}


@app.get("/v1/ready", dependencies=[Depends(require_secret)])
def ready():
    with db.connect() as con:
        rows = con.execute(
            "SELECT hash, namespace, key, source_crc, source FROM strings WHERE status = 'ready' ORDER BY created LIMIT ?",
            (config.MAX_RELEASE,),
        ).fetchall()
    return {"strings": [dict(r) for r in rows]}


@app.post("/v1/ack", dependencies=[Depends(require_secret)])
def ack(body: Ack):
    expected = f"{config.RELEASE_PREFIX}v{body.version}/{config.PAK_NAME}"
    if body.url != expected:
        raise HTTPException(400, "Niepoprawny adres wydania")
    with db.connect() as con:
        current = json.loads(db.get_meta(con, "manifest", "{}"))
        if body.version < current.get("version", 0):
            raise HTTPException(409, "Starsza wersja niż aktualna")
        now = time.time()
        con.executemany(
            "UPDATE strings SET status = 'released', updated = ? WHERE hash = ? AND status IN ('translated', 'ready')",
            [(now, h) for h in body.hashes],
        )
        con.executemany(
            "UPDATE strings SET status = 'review', updated = ? WHERE hash = ? AND status = 'ready'",
            [(now, h) for h in body.review],
        )
        manifest = {
            "version": body.version,
            "sha256": body.sha256,
            "url": body.url,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        db.set_meta(con, "manifest", json.dumps(manifest))
    return {"released": len(body.hashes)}
