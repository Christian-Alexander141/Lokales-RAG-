from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def query_terms(query: str) -> list[str]:
    """Build a safe FTS query from user input instead of exposing FTS syntax."""
    return re.findall(r"[^\W_]+", query or "", flags=re.UNICODE)


class Database:
    """Small thread-safe SQLite repository for documents and their chunks."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            str(self.path), check_same_thread=False, timeout=30
        )
        self._connection.row_factory = sqlite3.Row
        with self._lock:
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute("PRAGMA busy_timeout = 30000")
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.executescript(self.SCHEMA)
            self._connection.commit()

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        application TEXT NOT NULL DEFAULT '',
        sha256 TEXT NOT NULL,
        suffix TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'ready',
        error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        sha256 TEXT NOT NULL,
        name TEXT NOT NULL,
        mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
        path TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT '',
        page INTEGER,
        width INTEGER,
        height INTEGER,
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        chunk_index INTEGER NOT NULL,
        content TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'text',
        source TEXT NOT NULL DEFAULT '',
        page INTEGER,
        image_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
        embedding TEXT,
        created_at TEXT NOT NULL,
        UNIQUE(document_id, chunk_index)
    );

    CREATE TABLE IF NOT EXISTS image_cache (
        sha256 TEXT PRIMARY KEY,
        ocr_text TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
        content,
        document_id UNINDEXED,
        application UNINDEXED,
        tokenize='unicode61'
    );

    CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);
    CREATE INDEX IF NOT EXISTS idx_images_document ON images(document_id);
    CREATE INDEX IF NOT EXISTS idx_documents_application ON documents(application);
    """

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def replace_document(
        self,
        *,
        path: str,
        name: str,
        application: str,
        sha256: str,
        suffix: str,
        chunks: list[dict[str, Any]],
        images: list[dict[str, Any]],
    ) -> int:
        """Replace one document and its index atomically."""
        with self._lock, self._connection:
            old = self._connection.execute(
                "SELECT id FROM documents WHERE path = ?", (path,)
            ).fetchone()
            if old:
                self._delete_document_locked(int(old["id"]))
            now = utc_now()
            cursor = self._connection.execute(
                """INSERT INTO documents
                   (path, name, application, sha256, suffix, status, error,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'ready', '', ?, ?)""",
                (path, name, application.strip(), sha256, suffix, now, now),
            )
            document_id = int(cursor.lastrowid)
            image_ids: dict[int, int] = {}
            for index, image in enumerate(images):
                cursor = self._connection.execute(
                    """INSERT INTO images
                       (document_id, sha256, name, mime_type, path, source, page,
                        width, height, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        document_id,
                        image["sha256"],
                        image["name"],
                        image.get("mime_type", "application/octet-stream"),
                        image["path"],
                        image.get("source", ""),
                        image.get("page"),
                        image.get("width"),
                        image.get("height"),
                        now,
                    ),
                )
                image_ids[index] = int(cursor.lastrowid)

            for index, chunk in enumerate(chunks):
                image_index = chunk.get("image_index")
                image_id = image_ids.get(image_index) if image_index is not None else None
                embedding = chunk.get("embedding")
                if embedding is not None and not isinstance(embedding, str):
                    embedding = json.dumps(embedding, ensure_ascii=False)
                cursor = self._connection.execute(
                    """INSERT INTO chunks
                       (document_id, chunk_index, content, kind, source, page,
                        image_id, embedding, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        document_id,
                        index,
                        chunk["content"],
                        chunk.get("kind", "text"),
                        chunk.get("source", ""),
                        chunk.get("page"),
                        image_id,
                        embedding,
                        now,
                    ),
                )
                chunk_id = int(cursor.lastrowid)
                self._connection.execute(
                    """INSERT INTO chunk_fts(rowid, content, document_id, application)
                       VALUES (?, ?, ?, ?)""",
                    (chunk_id, chunk["content"], document_id, application.strip()),
                )
            return document_id

    def _delete_document_locked(self, document_id: int) -> list[str]:
        rows = self._connection.execute(
            "SELECT path FROM images WHERE document_id = ?", (document_id,)
        ).fetchall()
        self._connection.execute(
            """DELETE FROM chunk_fts WHERE rowid IN
               (SELECT id FROM chunks WHERE document_id = ?)""",
            (document_id,),
        )
        self._connection.execute(
            "DELETE FROM documents WHERE id = ?", (document_id,)
        )
        return [row["path"] for row in rows]

    def delete_document(self, document_id: int) -> list[str]:
        with self._lock, self._connection:
            return self._delete_document_locked(document_id)

    def get_document(self, document_id: int) -> dict[str, Any] | None:
        with self._lock:
            return _dict(
                self._connection.execute(
                    """SELECT d.*,
                              (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id)
                                AS chunk_count,
                              (SELECT COUNT(*) FROM images i WHERE i.document_id = d.id)
                                AS image_count
                       FROM documents d WHERE d.id = ?""",
                    (document_id,),
                ).fetchone()
            )

    def get_document_by_path(self, path: str) -> dict[str, Any] | None:
        with self._lock:
            return _dict(
                self._connection.execute(
                    """SELECT d.*,
                              (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id)
                                AS chunk_count,
                              (SELECT COUNT(*) FROM images i WHERE i.document_id = d.id)
                                AS image_count
                       FROM documents d WHERE d.path = ?""",
                    (path,),
                ).fetchone()
            )

    def list_documents(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT d.*,
                          (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id)
                            AS chunk_count,
                          (SELECT COUNT(*) FROM images i WHERE i.document_id = d.id)
                            AS image_count
                   FROM documents d ORDER BY d.updated_at DESC, d.id DESC"""
            ).fetchall()
            return [dict(row) for row in rows]

    def list_applications(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT application, COUNT(*) AS document_count
                   FROM documents WHERE application <> ''
                   GROUP BY application ORDER BY application COLLATE NOCASE"""
            ).fetchall()
            return [dict(row) for row in rows]

    def _filters(
        self, application: str | None, document_ids: Iterable[int] | None, alias: str = "d"
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if application and application.strip() and application != "*":
            clauses.append(f"LOWER({alias}.application) = LOWER(?)")
            params.append(application.strip())
        ids = [int(value) for value in (document_ids or [])]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            clauses.append(f"{alias}.id IN ({placeholders})" if alias == "d" else f"c.document_id IN ({placeholders})")
            params.extend(ids)
        return clauses, params

    def search_chunks(
        self,
        query: str,
        *,
        application: str | None = None,
        document_ids: Iterable[int] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 50))
        terms = query_terms(query)
        filters, filter_params = self._filters(application, document_ids)
        filter_sql = (" AND " + " AND ".join(filters)) if filters else ""
        with self._lock:
            if terms:
                match = " OR ".join(
                    '"' + term.replace('"', '""') + '"' for term in terms
                )
                sql = f"""SELECT c.id, c.document_id, c.content, c.kind, c.source,
                                 c.page, c.image_id, c.embedding,
                                 d.name AS document_name, d.path AS document_path,
                                 d.application, bm25(chunk_fts) AS rank
                          FROM chunk_fts
                          JOIN chunks c ON c.id = chunk_fts.rowid
                          JOIN documents d ON d.id = c.document_id
                          WHERE chunk_fts MATCH ?{filter_sql}
                          ORDER BY rank LIMIT ?"""
                try:
                    rows = self._connection.execute(
                        sql, [match, *filter_params, limit]
                    ).fetchall()
                    return [self._search_row(row) for row in rows]
                except sqlite3.OperationalError:
                    # A malformed/unsupported FTS query must not break search.
                    pass
            # Fallback for empty queries and SQLite builds with FTS issues.
            clauses = []
            params: list[Any] = []
            for term in terms:
                escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                clauses.append("LOWER(c.content) LIKE LOWER(?) ESCAPE char(92)")
                params.append(f"%{escaped}%")
            where = " AND ".join(clauses)
            if where:
                where = "WHERE " + where + filter_sql
            elif filters:
                where = "WHERE " + " AND ".join(filters)
            else:
                where = ""
            sql = f"""SELECT c.id, c.document_id, c.content, c.kind, c.source,
                             c.page, c.image_id, c.embedding,
                             d.name AS document_name, d.path AS document_path,
                             d.application, 0.0 AS rank
                      FROM chunks c JOIN documents d ON d.id = c.document_id
                      {where} ORDER BY c.id DESC LIMIT ?"""
            rows = self._connection.execute(
                sql, [*params, *filter_params, limit]
            ).fetchall()
            return [self._search_row(row) for row in rows]

    @staticmethod
    def _search_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        rank = float(value.pop("rank", 0.0) or 0.0)
        value["score"] = -rank if rank else 0.0
        return value

    def embedded_chunks(
        self,
        *,
        application: str | None = None,
        document_ids: Iterable[int] | None = None,
    ) -> list[dict[str, Any]]:
        filters, params = self._filters(application, document_ids)
        where = "WHERE c.embedding IS NOT NULL"
        if filters:
            where += " AND " + " AND ".join(filters)
        with self._lock:
            rows = self._connection.execute(
                f"""SELECT c.id, c.document_id, c.content, c.kind, c.source,
                           c.page, c.image_id, c.embedding,
                           d.name AS document_name, d.path AS document_path,
                           d.application, 0.0 AS rank
                    FROM chunks c JOIN documents d ON d.id = c.document_id
                    {where}""",
                params,
            ).fetchall()
            return [self._search_row(row) for row in rows]

    def get_image(self, image_id: int) -> dict[str, Any] | None:
        with self._lock:
            return _dict(
                self._connection.execute(
                    """SELECT i.*, d.name AS document_name, d.application
                       FROM images i JOIN documents d ON d.id = i.document_id
                       WHERE i.id = ?""",
                    (image_id,),
                ).fetchone()
            )

    def get_cache(self, sha256: str) -> dict[str, Any] | None:
        with self._lock:
            return _dict(
                self._connection.execute(
                    "SELECT * FROM image_cache WHERE sha256 = ?", (sha256,)
                ).fetchone()
            )

    def set_cache(self, sha256: str, ocr_text: str, description: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """INSERT INTO image_cache(sha256, ocr_text, description, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(sha256) DO UPDATE SET
                     ocr_text = excluded.ocr_text,
                     description = excluded.description,
                     updated_at = excluded.updated_at""",
                (sha256, ocr_text, description, utc_now()),
            )

    def backup_to(self, destination: Path | str) -> None:
        """Write a consistent SQLite backup while holding the repository lock."""
        target_path = Path(destination)
        if target_path.exists():
            raise FileExistsError(f"Backup-Ziel existiert bereits: {target_path}")
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            target = sqlite3.connect(str(target_path))
            try:
                self._connection.backup(target)
                target.commit()
            finally:
                target.close()

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._connection.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """INSERT INTO settings(key, value) VALUES (?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                (key, value),
            )

    def get_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self._connection.execute("SELECT key, value FROM settings").fetchall()
            return {row["key"]: row["value"] for row in rows}

    def stats(self) -> dict[str, int]:
        with self._lock:
            values = {}
            for table, key in (
                ("documents", "documents"),
                ("chunks", "chunks"),
                ("images", "images"),
            ):
                values[key] = int(
                    self._connection.execute(
                        f"SELECT COUNT(*) FROM {table}"
                    ).fetchone()[0]
                )
            values["applications"] = int(
                self._connection.execute(
                    "SELECT COUNT(DISTINCT application) FROM documents WHERE application <> ''"
                ).fetchone()[0]
            )
            return values
