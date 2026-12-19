import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("DB_PATH", "server/spolszczenie.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS strings (
    hash TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    key TEXT NOT NULL,
    source_crc INTEGER NOT NULL,
    source TEXT NOT NULL,
    game_build TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    text TEXT,
    origin TEXT,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS strings_status ON strings(status);
CREATE TABLE IF NOT EXISTS reports (
    hash TEXT NOT NULL,
    reporter TEXT NOT NULL,
    PRIMARY KEY (hash, reporter)
);
CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, chars INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@contextmanager
def connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    with connect() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)


def get_meta(con, name, default=None):
    row = con.execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()
    return row["value"] if row else default


def set_meta(con, name, value):
    con.execute(
        "INSERT INTO meta (name, value) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
        (name, value),
    )
