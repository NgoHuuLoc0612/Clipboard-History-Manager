import sqlite3
import json
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Optional

DB_PATH = Path("clipboard_history.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS clips (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    content     TEXT    NOT NULL,
    content_type TEXT   NOT NULL DEFAULT 'text',
    hash        TEXT    NOT NULL,
    size        INTEGER NOT NULL DEFAULT 0,
    tags        TEXT    NOT NULL DEFAULT '[]',
    pinned      INTEGER NOT NULL DEFAULT 0,
    favorite    INTEGER NOT NULL DEFAULT 0,
    source_app  TEXT,
    preview     TEXT,
    word_count  INTEGER NOT NULL DEFAULT 0,
    char_count  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    accessed_at TEXT    NOT NULL,
    access_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS collections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    color       TEXT    NOT NULL DEFAULT '#6366f1',
    icon        TEXT    NOT NULL DEFAULT 'folder',
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS clip_collections (
    clip_id       INTEGER NOT NULL,
    collection_id INTEGER NOT NULL,
    PRIMARY KEY (clip_id, collection_id),
    FOREIGN KEY (clip_id) REFERENCES clips(id) ON DELETE CASCADE,
    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_clips_hash        ON clips(hash);
CREATE INDEX IF NOT EXISTS idx_clips_created_at  ON clips(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_clips_pinned      ON clips(pinned DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_clips_favorite    ON clips(favorite);
CREATE INDEX IF NOT EXISTS idx_clips_content_type ON clips(content_type);
"""

DEFAULT_SETTINGS = {
    "max_history": "500",
    "dedup_enabled": "true",
    "auto_categorize": "true",
    "retention_days": "30",
}


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_conn()
    conn.executescript(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
    conn.commit()
    conn.close()


def _detect_type(text: str) -> str:
    import re
    t = text.strip()
    if re.match(r'^https?://', t): return 'url'
    if re.match(r'^[\w._%+\-]+@[\w.\-]+\.[a-zA-Z]{2,}$', t): return 'email'
    if re.match(r'^#[0-9a-fA-F]{3,8}$', t) or re.match(r'^rgba?\(', t): return 'color'
    if re.match(r'^\s*[\{\[]', t) and (t.endswith('}') or t.endswith(']')):
        try: json.loads(t); return 'json'
        except: pass
    if '\n' in t and len(t) > 200: return 'code'
    if re.match(r'^[\d\s\+\-\(\)\.]{7,20}$', t): return 'phone'
    return 'text'


def add_clip(content: str, source_app: str = None) -> Optional[dict]:
    if not content or not content.strip():
        return None
    content = content.strip()
    h = hashlib.sha256(content.encode()).hexdigest()

    conn = get_conn()
    try:
        existing = conn.execute("SELECT id FROM clips WHERE hash=?", (h,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE clips SET accessed_at=?, access_count=access_count+1 WHERE id=?",
                (datetime.utcnow().isoformat(), existing["id"])
            )
            conn.commit()
            row = conn.execute("SELECT * FROM clips WHERE id=?", (existing["id"],)).fetchone()
            return dict(row)

        now = datetime.utcnow().isoformat()
        ctype = _detect_type(content)
        words = len(content.split())
        preview = content[:200] + ("…" if len(content) > 200 else "")

        cur = conn.execute("""
            INSERT INTO clips(content, content_type, hash, size, tags, pinned, favorite,
                              source_app, preview, word_count, char_count, created_at, accessed_at, access_count)
            VALUES(?,?,?,?,?,0,0,?,?,?,?,?,?,1)
        """, (content, ctype, h, len(content.encode()), '[]', source_app,
              preview, words, len(content), now, now))
        conn.commit()

        # Enforce max history
        max_h = int(get_setting(conn, "max_history"))
        conn.execute("""
            DELETE FROM clips WHERE id IN (
                SELECT id FROM clips WHERE pinned=0
                ORDER BY created_at ASC LIMIT MAX(0, (SELECT COUNT(*) FROM clips WHERE pinned=0) - ?)
            )
        """, (max_h,))
        conn.commit()

        row = conn.execute("SELECT * FROM clips WHERE id=?", (cur.lastrowid,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def get_clips(search: str = "", ctype: str = "", pinned_only: bool = False,
              favorites_only: bool = False, limit: int = 100, offset: int = 0) -> list:
    conn = get_conn()
    try:
        where = ["1=1"]
        params = []
        if search:
            where.append("content LIKE ?")
            params.append(f"%{search}%")
        if ctype:
            where.append("content_type=?")
            params.append(ctype)
        if pinned_only:
            where.append("pinned=1")
        if favorites_only:
            where.append("favorite=1")

        query = f"""
            SELECT * FROM clips WHERE {' AND '.join(where)}
            ORDER BY pinned DESC, created_at DESC
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_clip(clip_id: int) -> Optional[dict]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
        if row:
            conn.execute("UPDATE clips SET accessed_at=?, access_count=access_count+1 WHERE id=?",
                         (datetime.utcnow().isoformat(), clip_id))
            conn.commit()
        return dict(row) if row else None
    finally:
        conn.close()


def update_clip(clip_id: int, **fields) -> Optional[dict]:
    allowed = {"pinned", "favorite", "tags", "content"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return None
    conn = get_conn()
    try:
        sets = ", ".join(f"{k}=?" for k in updates)
        vals = list(updates.values()) + [clip_id]
        conn.execute(f"UPDATE clips SET {sets} WHERE id=?", vals)
        conn.commit()
        return dict(conn.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
    finally:
        conn.close()


def delete_clip(clip_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM clips WHERE id=?", (clip_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def delete_clips(ids: list) -> int:
    if not ids:
        return 0
    conn = get_conn()
    try:
        placeholders = ",".join("?" * len(ids))
        cur = conn.execute(f"DELETE FROM clips WHERE id IN ({placeholders})", ids)
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def clear_history(keep_pinned: bool = True) -> int:
    conn = get_conn()
    try:
        if keep_pinned:
            cur = conn.execute("DELETE FROM clips WHERE pinned=0")
        else:
            cur = conn.execute("DELETE FROM clips")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def get_stats() -> dict:
    conn = get_conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM clips").fetchone()[0]
        by_type = conn.execute(
            "SELECT content_type, COUNT(*) as cnt FROM clips GROUP BY content_type"
        ).fetchall()
        total_size = conn.execute("SELECT COALESCE(SUM(size),0) FROM clips").fetchone()[0]
        pinned = conn.execute("SELECT COUNT(*) FROM clips WHERE pinned=1").fetchone()[0]
        favorites = conn.execute("SELECT COUNT(*) FROM clips WHERE favorite=1").fetchone()[0]
        recent_24h = conn.execute(
            "SELECT COUNT(*) FROM clips WHERE created_at >= datetime('now','-1 day')"
        ).fetchone()[0]
        recent_7d = conn.execute(
            "SELECT COUNT(*) FROM clips WHERE created_at >= datetime('now','-7 days')"
        ).fetchone()[0]

        # Activity by hour (last 7 days)
        hourly = conn.execute("""
            SELECT strftime('%H', created_at) as hr, COUNT(*) as cnt
            FROM clips WHERE created_at >= datetime('now','-7 days')
            GROUP BY hr ORDER BY hr
        """).fetchall()

        # Activity by day (last 30 days)
        daily = conn.execute("""
            SELECT strftime('%Y-%m-%d', created_at) as day, COUNT(*) as cnt
            FROM clips WHERE created_at >= datetime('now','-30 days')
            GROUP BY day ORDER BY day
        """).fetchall()

        # Top content types
        type_dist = {row["content_type"]: row["cnt"] for row in by_type}

        # Most accessed
        top_accessed = conn.execute(
            "SELECT id, preview, access_count FROM clips ORDER BY access_count DESC LIMIT 5"
        ).fetchall()

        return {
            "total": total,
            "total_size_bytes": total_size,
            "pinned": pinned,
            "favorites": favorites,
            "recent_24h": recent_24h,
            "recent_7d": recent_7d,
            "by_type": type_dist,
            "hourly_activity": [{"hour": r["hr"], "count": r["cnt"]} for r in hourly],
            "daily_activity": [{"day": r["day"], "count": r["cnt"]} for r in daily],
            "top_accessed": [dict(r) for r in top_accessed],
        }
    finally:
        conn.close()


def get_setting(conn_or_key, key: str = None) -> Optional[str]:
    if isinstance(conn_or_key, str):
        conn = get_conn()
        key = conn_or_key
        try:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else None
        finally:
            conn.close()
    else:
        conn = conn_or_key
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None


def get_all_settings() -> dict:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def set_setting(key: str, value: str):
    conn = get_conn()
    try:
        conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, value))
        conn.commit()
    finally:
        conn.close()
