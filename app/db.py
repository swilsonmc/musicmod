"""Database access: MySQL when configured, otherwise a local SQLite file.

The rest of the app only uses the four helpers at the bottom (execute,
insert, fetch_all, fetch_one) with MySQL-style ``%s`` placeholders; for
SQLite they're translated here. Each call opens and closes its own
connection, which keeps the worker thread and the web request threads from
ever sharing one.

Schema changes: tables are created if missing, and columns added after a
table already existed are applied from ADD_COLUMNS, ignoring "duplicate
column" errors. (MySQL 8.0.46 rejects ``ADD COLUMN IF NOT EXISTS``.)
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime

from . import config

USE_MYSQL = bool(config.MYSQL_HOST)

if USE_MYSQL:
    import pymysql
    from pymysql.cursors import DictCursor

# One schema for both databases; {pk} and {now} differ between them.
SCHEMA = """
CREATE TABLE IF NOT EXISTS uploads (
    id {pk},
    original_filename VARCHAR(255) NOT NULL,
    stored_dir VARCHAR(255) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    error TEXT NULL,
    file_size_bytes BIGINT NULL,
    progress VARCHAR(255) NULL,
    created_at TIMESTAMP DEFAULT {now},
    started_at TIMESTAMP NULL,
    finished_at TIMESTAMP NULL
);

CREATE TABLE IF NOT EXISTS stems (
    id {pk},
    upload_id INT NOT NULL,
    stem_name VARCHAR(20) NOT NULL,
    file_path VARCHAR(500) NOT NULL,
    FOREIGN KEY (upload_id) REFERENCES uploads(id)
);

CREATE TABLE IF NOT EXISTS downloads (
    id {pk},
    url VARCHAR(500) NOT NULL,
    title VARCHAR(500) NULL,
    stored_dir VARCHAR(255) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    progress VARCHAR(255) NULL,
    error TEXT NULL,
    file_size_bytes BIGINT NULL,
    duration_seconds INT NULL,
    upload_id INT NULL,
    created_at TIMESTAMP DEFAULT {now},
    started_at TIMESTAMP NULL,
    finished_at TIMESTAMP NULL,
    FOREIGN KEY (upload_id) REFERENCES uploads(id)
);

CREATE TABLE IF NOT EXISTS midi_tracks (
    id {pk},
    upload_id INT NOT NULL,
    stem_name VARCHAR(20) NOT NULL,
    file_path VARCHAR(500) NOT NULL,
    method VARCHAR(20) NOT NULL,
    note_count INT NOT NULL,
    created_at TIMESTAMP DEFAULT {now},
    UNIQUE (upload_id, stem_name),
    FOREIGN KEY (upload_id) REFERENCES uploads(id)
);

CREATE TABLE IF NOT EXISTS jobs (
    id {pk},
    upload_id INT NOT NULL,
    kind VARCHAR(20) NOT NULL,
    step VARCHAR(40) NULL,
    params TEXT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'queued',
    progress VARCHAR(255) NULL,
    error TEXT NULL,
    created_at TIMESTAMP DEFAULT {now},
    started_at TIMESTAMP NULL,
    finished_at TIMESTAMP NULL,
    FOREIGN KEY (upload_id) REFERENCES uploads(id)
);

CREATE TABLE IF NOT EXISTS model_runs (
    id {pk},
    upload_id INT NOT NULL,
    step VARCHAR(40) NOT NULL,
    model VARCHAR(200) NOT NULL,
    seconds FLOAT NOT NULL,
    audio_seconds FLOAT NULL,
    finished_at TIMESTAMP DEFAULT {now}
)
"""

ADD_COLUMNS = [
    "ALTER TABLE uploads ADD COLUMN file_size_bytes BIGINT NULL",
    "ALTER TABLE uploads ADD COLUMN progress VARCHAR(255) NULL",
    "ALTER TABLE uploads ADD COLUMN started_at TIMESTAMP NULL",
    "ALTER TABLE uploads ADD COLUMN finished_at TIMESTAMP NULL",
    "ALTER TABLE uploads ADD COLUMN transcribe_status VARCHAR(20) NULL",
    "ALTER TABLE uploads ADD COLUMN transcribe_progress VARCHAR(255) NULL",
    "ALTER TABLE uploads ADD COLUMN transcribe_error TEXT NULL",
    "ALTER TABLE uploads ADD COLUMN transcribe_started_at TIMESTAMP NULL",
    "ALTER TABLE uploads ADD COLUMN transcribe_finished_at TIMESTAMP NULL",
    "ALTER TABLE uploads ADD COLUMN duration_seconds FLOAT NULL",
    # Where a stem came from: the separation step and model that made it, and
    # for a split of another stem (kick from drums), that parent stem's name.
    "ALTER TABLE stems ADD COLUMN step VARCHAR(40) NULL",
    "ALTER TABLE stems ADD COLUMN model VARCHAR(200) NULL",
    "ALTER TABLE stems ADD COLUMN parent_stem VARCHAR(20) NULL",
]

if not USE_MYSQL:
    # Python 3.12 deprecates sqlite3's implicit datetime conversion; store
    # local time as text in the same shape MySQL shows it.
    sqlite3.register_adapter(datetime, lambda d: d.isoformat(" ", "seconds"))


def _schema_sql() -> str:
    if USE_MYSQL:
        return SCHEMA.format(pk="INT AUTO_INCREMENT PRIMARY KEY", now="CURRENT_TIMESTAMP")
    # SQLite's CURRENT_TIMESTAMP is UTC; every other time here is local.
    return SCHEMA.format(pk="INTEGER PRIMARY KEY AUTOINCREMENT", now="(datetime('now', 'localtime'))")


def _dict_row(cursor, row):
    return {col[0]: value for col, value in zip(cursor.description, row)}


@contextmanager
def _cursor():
    if USE_MYSQL:
        conn = pymysql.connect(
            host=config.MYSQL_HOST, user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
            database=config.MYSQL_DATABASE, cursorclass=DictCursor, autocommit=True,
        )
    else:
        config.SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(config.SQLITE_PATH, timeout=30, isolation_level=None)
        conn.row_factory = _dict_row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
    try:
        cur = conn.cursor()
        try:
            yield cur
        finally:
            cur.close()
    finally:
        conn.close()


def _sql(sql: str) -> str:
    return sql if USE_MYSQL else sql.replace("%s", "?")


def execute(sql: str, params: tuple = ()) -> int:
    """Runs one statement; returns the number of rows it changed."""
    with _cursor() as cur:
        cur.execute(_sql(sql), params)
        return cur.rowcount


def insert(sql: str, params: tuple = ()) -> int:
    """Runs one INSERT; returns the new row's id."""
    with _cursor() as cur:
        cur.execute(_sql(sql), params)
        return cur.lastrowid


def fetch_all(sql: str, params: tuple = ()) -> list[dict]:
    with _cursor() as cur:
        cur.execute(_sql(sql), params)
        return list(cur.fetchall())


def fetch_one(sql: str, params: tuple = ()) -> dict | None:
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def update(table: str, row_id: int, **fields) -> None:
    """UPDATE <table> SET <fields> WHERE id = row_id. Column names come from
    this app's own code, never from a request, so building them in is safe."""
    if not fields:
        return
    set_clause = ", ".join(f"{name} = %s" for name in fields)
    execute(f"UPDATE {table} SET {set_clause} WHERE id = %s", (*fields.values(), row_id))


def init_schema() -> None:
    with _cursor() as cur:
        for statement in _schema_sql().strip().split(";"):
            if statement.strip():
                cur.execute(statement)
        for statement in ADD_COLUMNS:
            try:
                cur.execute(statement)
            except Exception as exc:  # pymysql OperationalError 1060 / sqlite "duplicate column name"
                if "duplicate column" not in str(exc).lower() and getattr(exc, "args", [None])[0] != 1060:
                    raise
