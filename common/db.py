from __future__ import annotations

import sqlite3
from pathlib import Path

NEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
    id INTEGER PRIMARY KEY,
    source TEXT,
    special_symbol_0 TEXT,
    timestamp TEXT,
    timestamp_pulled TEXT,
    content TEXT,
    news_id TEXT,
    author TEXT,
    link TEXT UNIQUE,
    special_symbol_1 TEXT,
    special_symbol_2 TEXT,
    special_symbol_3 TEXT
);
"""


def init_news_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute(NEWS_SCHEMA)
        conn.commit()
    finally:
        conn.close()
    return path
