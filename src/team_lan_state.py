"""Publish the address of a live team listener to the host dashboard."""
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit


def publish_lan(db, url, pid, now):
    port = urlsplit(url).port or 80
    db.execute("""CREATE TABLE IF NOT EXISTS lan_listener (
        port INTEGER PRIMARY KEY, url TEXT NOT NULL, pid INTEGER NOT NULL, seen REAL NOT NULL)""")
    db.execute("INSERT OR REPLACE INTO lan_listener VALUES(?,?,?,?)", (port, url, pid, now))


def active_lan_url(db_path, *, now=None):
    path = Path(db_path)
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
            AND name IN ('lan_listener','host_instances')""").fetchone()[0]
        if tables != 2:
            return None
        cutoff = (time.time() if now is None else now) - 20
        row = db.execute("""SELECT lan.url FROM lan_listener lan JOIN host_instances host
            ON host.port=lan.port AND host.pid=lan.pid WHERE host.stopping=0
            AND lan.seen>=host.started AND lan.seen>=? ORDER BY lan.seen DESC LIMIT 1""", (cutoff,)).fetchone()
        return row[0] if row else None
