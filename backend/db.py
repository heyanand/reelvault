"""SQLite + FTS5 persistence layer for ReelVault."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS reels (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    source_type TEXT NOT NULL DEFAULT 'url',
    author_handle TEXT NOT NULL DEFAULT '',
    author_name TEXT NOT NULL DEFAULT '',
    caption TEXT NOT NULL DEFAULT '',
    collection TEXT NOT NULL DEFAULT 'Saved',
    saved_at TEXT NOT NULL DEFAULT '',
    duration_sec REAL,
    thumbnail_url TEXT NOT NULL DEFAULT '',
    video_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    error_message TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    on_screen_text TEXT NOT NULL DEFAULT '',
    visual_description TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    key_moments_json TEXT NOT NULL DEFAULT '[]',
    embedding BLOB,
    embedding_model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reels_collection ON reels(collection);
CREATE INDEX IF NOT EXISTS idx_reels_status ON reels(status);
CREATE INDEX IF NOT EXISTS idx_reels_saved_at ON reels(saved_at DESC);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS reels_fts USING fts5(
    reel_id UNINDEXED,
    title,
    caption,
    summary,
    transcript,
    on_screen_text,
    visual_description,
    tags,
    notes,
    author_handle,
    author_name,
    collection,
    tokenize = 'porter unicode61 remove_diacritics 2'
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ReelRepository:
    """Thread-safe SQLite repository managing reels and FTS5 index."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def _sync_fts(self, conn: sqlite3.Connection, row: dict[str, Any]) -> None:
        tags_text = " ".join(row.get("tags", []))
        conn.execute("DELETE FROM reels_fts WHERE reel_id = ?", (row["id"],))
        conn.execute(
            """
            INSERT INTO reels_fts (
                reel_id, title, caption, summary, transcript, on_screen_text,
                visual_description, tags, notes, author_handle, author_name, collection
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                row.get("title", ""),
                row.get("caption", ""),
                row.get("summary", ""),
                row.get("transcript", ""),
                row.get("on_screen_text", ""),
                row.get("visual_description", ""),
                tags_text,
                row.get("notes", ""),
                row.get("author_handle", ""),
                row.get("author_name", ""),
                row.get("collection", ""),
            ),
        )

    @staticmethod
    def _hydrate_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        try:
            d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
        except json.JSONDecodeError:
            d["tags"] = []
        try:
            d["key_moments"] = json.loads(d.pop("key_moments_json", "[]") or "[]")
        except json.JSONDecodeError:
            d["key_moments"] = []
        return d

    def count_reels(self) -> int:
        with self.connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM reels").fetchone()[0])

    def get_reel(self, reel_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM reels WHERE id = ?", (reel_id,)).fetchone()
            return self._hydrate_row(row)

    def get_reel_by_url(self, url: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM reels WHERE url = ?", (url,)).fetchone()
            return self._hydrate_row(row)

    def list_reels(
        self,
        *,
        collection: str | None = None,
        status: str | None = None,
        sort: str = "saved_desc",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if collection and collection.lower() != "all":
            clauses.append("collection = ?")
            params.append(collection)
        if status and status.lower() != "all":
            clauses.append("status = ?")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_sql = "ORDER BY saved_at DESC, created_at DESC"
        if sort == "saved_asc":
            order_sql = "ORDER BY saved_at ASC, created_at ASC"

        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM reels {where_sql} {order_sql} LIMIT ?",
                (*params, limit),
            ).fetchall()
            return [self._hydrate_row(r) for r in rows if r is not None]

    def upsert_reel(self, data: dict[str, Any]) -> tuple[str, bool]:
        """Insert or merge a reel. Returns (reel_id, created_bool)."""
        now = utc_now_iso()
        existing = self.get_reel(data["id"]) or self.get_reel_by_url(data["url"])

        if existing is None:
            record = {
                "id": data["id"],
                "url": data["url"],
                "source_type": data.get("source_type", "url"),
                "author_handle": data.get("author_handle", ""),
                "author_name": data.get("author_name", ""),
                "caption": data.get("caption", ""),
                "collection": (data.get("collection") or "Saved").strip() or "Saved",
                "saved_at": data.get("saved_at") or now,
                "duration_sec": data.get("duration_sec"),
                "thumbnail_url": data.get("thumbnail_url", ""),
                "video_path": data.get("video_path", ""),
                "status": data.get("status", "pending"),
                "error_message": data.get("error_message", ""),
                "title": data.get("title", ""),
                "summary": data.get("summary", ""),
                "transcript": data.get("transcript", ""),
                "on_screen_text": data.get("on_screen_text", ""),
                "visual_description": data.get("visual_description", ""),
                "notes": data.get("notes", ""),
                "tags": list(data.get("tags", [])),
                "key_moments": list(data.get("key_moments", [])),
                "embedding": data.get("embedding"),
                "embedding_model": data.get("embedding_model", ""),
                "created_at": now,
                "updated_at": now,
            }
            with self.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO reels (
                        id, url, source_type, author_handle, author_name, caption, collection,
                        saved_at, duration_sec, thumbnail_url, video_path, status, error_message,
                        title, summary, transcript, on_screen_text, visual_description, notes,
                        tags_json, key_moments_json, embedding, embedding_model, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record["id"],
                        record["url"],
                        record["source_type"],
                        record["author_handle"],
                        record["author_name"],
                        record["caption"],
                        record["collection"],
                        record["saved_at"],
                        record["duration_sec"],
                        record["thumbnail_url"],
                        record["video_path"],
                        record["status"],
                        record["error_message"],
                        record["title"],
                        record["summary"],
                        record["transcript"],
                        record["on_screen_text"],
                        record["visual_description"],
                        record["notes"],
                        json.dumps(record["tags"]),
                        json.dumps(record["key_moments"]),
                        record["embedding"],
                        record["embedding_model"],
                        record["created_at"],
                        record["updated_at"],
                    ),
                )
                self._sync_fts(conn, record)
            return record["id"], True

        # Merge non-empty incoming fields into existing record
        merged = dict(existing)
        for key in (
            "author_handle",
            "author_name",
            "caption",
            "thumbnail_url",
            "video_path",
            "title",
            "summary",
            "transcript",
            "on_screen_text",
            "visual_description",
            "notes",
            "error_message",
            "embedding_model",
        ):
            val = data.get(key)
            if val is not None and val != "":
                merged[key] = val

        if data.get("collection") and (
            existing.get("collection") in ("", "Saved") or data.get("force_collection")
        ):
            merged["collection"] = data["collection"].strip() or "Saved"

        if data.get("saved_at") and not existing.get("saved_at"):
            merged["saved_at"] = data["saved_at"]
        if data.get("duration_sec") is not None:
            merged["duration_sec"] = data["duration_sec"]
        if data.get("status"):
            merged["status"] = data["status"]
        if "error_message" in data and data["error_message"] == "":
            merged["error_message"] = ""
        if data.get("tags"):
            merged["tags"] = list(data["tags"])
        if data.get("key_moments"):
            merged["key_moments"] = list(data["key_moments"])
        if data.get("embedding") is not None:
            merged["embedding"] = data["embedding"]
        merged["updated_at"] = now

        with self.connect() as conn:
            conn.execute(
                """
                UPDATE reels SET
                    author_handle = ?, author_name = ?, caption = ?, collection = ?,
                    saved_at = ?, duration_sec = ?, thumbnail_url = ?, video_path = ?,
                    status = ?, error_message = ?, title = ?, summary = ?, transcript = ?,
                    on_screen_text = ?, visual_description = ?, notes = ?,
                    tags_json = ?, key_moments_json = ?, embedding = ?, embedding_model = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    merged["author_handle"],
                    merged["author_name"],
                    merged["caption"],
                    merged["collection"],
                    merged["saved_at"],
                    merged["duration_sec"],
                    merged["thumbnail_url"],
                    merged["video_path"],
                    merged["status"],
                    merged["error_message"],
                    merged["title"],
                    merged["summary"],
                    merged["transcript"],
                    merged["on_screen_text"],
                    merged["visual_description"],
                    merged["notes"],
                    json.dumps(merged["tags"]),
                    json.dumps(merged["key_moments"]),
                    merged["embedding"],
                    merged["embedding_model"],
                    merged["updated_at"],
                    merged["id"],
                ),
            )
            self._sync_fts(conn, merged)
        return merged["id"], False

    def update_fields(self, reel_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_reel(reel_id)
        if existing is None:
            return None
        merged = dict(existing)
        for k, v in updates.items():
            if v is not None:
                merged[k] = v
        merged["updated_at"] = utc_now_iso()

        with self.connect() as conn:
            conn.execute(
                """
                UPDATE reels SET
                    title = ?, collection = ?, caption = ?, notes = ?,
                    tags_json = ?, status = ?, error_message = ?,
                    embedding = ?, embedding_model = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    merged["title"],
                    merged["collection"],
                    merged["caption"],
                    merged["notes"],
                    json.dumps(merged["tags"]),
                    merged["status"],
                    merged["error_message"],
                    merged["embedding"],
                    merged["embedding_model"],
                    merged["updated_at"],
                    reel_id,
                ),
            )
            self._sync_fts(conn, merged)
        return merged

    def delete_reel(self, reel_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM reels WHERE id = ?", (reel_id,))
            conn.execute("DELETE FROM reels_fts WHERE reel_id = ?", (reel_id,))
            return cur.rowcount > 0

    def delete_demo_reels(self) -> int:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM reels WHERE source_type = 'demo'"
            ).fetchall()
            ids = [r["id"] for r in rows]
            for rid in ids:
                conn.execute("DELETE FROM reels_fts WHERE reel_id = ?", (rid,))
            conn.execute("DELETE FROM reels WHERE source_type = 'demo'")
            return len(ids)

    def get_collections(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT collection AS name, COUNT(*) AS count
                FROM reels
                GROUP BY collection
                ORDER BY count DESC, name ASC
                """
            ).fetchall()
            return [{"name": r["name"], "count": int(r["count"])} for r in rows]

    def get_status_counts(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM reels GROUP BY status"
            ).fetchall()
            counts = {r["status"]: int(r["c"]) for r in rows}
            demo_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM reels WHERE source_type = 'demo'"
                ).fetchone()[0]
            )
            total = sum(counts.values())
            return {
                "total": total,
                "indexed": counts.get("indexed", 0),
                "pending": counts.get("pending", 0),
                "processing": counts.get("downloading", 0) + counts.get("analyzing", 0),
                "error": counts.get("error", 0),
                "demo": demo_count,
            }

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?",
                (key,),
            ).fetchone()
            return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, utc_now_iso()),
            )
