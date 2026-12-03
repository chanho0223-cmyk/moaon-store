"""SQLite 접근 계층. 매장 격리는 항상 store_id 조건으로 강제한다."""
import sqlite3
from pathlib import Path

from flask import current_app, g


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        db_path = current_app.config["DATABASE"]
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 20000")
        g.db = conn
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    db = get_db()
    schema = (Path(__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")
    db.executescript(schema)
    db.commit()


def query(sql: str, params=(), one: bool = False):
    cur = get_db().execute(sql, params)
    rows = cur.fetchall()
    cur.close()
    if one:
        return rows[0] if rows else None
    return rows


def query_dict(sql: str, params=(), one: bool = False):
    rows = query(sql, params)
    if one:
        return dict(rows) if rows else None
    return [dict(r) for r in rows]


def execute(sql: str, params=()) -> int:
    db = get_db()
    cur = db.execute(sql, params)
    db.commit()
    last_id = cur.lastrowid
    cur.close()
    return last_id


def execute_rowcount(sql: str, params=()) -> int:
    db = get_db()
    cur = db.execute(sql, params)
    db.commit()
    n = cur.rowcount
    cur.close()
    return n
