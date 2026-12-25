from __future__ import annotations

import json
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig
from .database import Database, utc_now


class BackupManager:
    """Create downloadable, local ZIP backups of the index and its caches."""

    def __init__(self, config: AppConfig, database: Database):
        self.config = config
        self.db = database
        self.config.ensure_dirs()

    @staticmethod
    def _metadata(path: Path) -> dict[str, Any]:
        stat = path.stat()
        return {
            "name": path.name,
            "size": stat.st_size,
            "created_at": datetime.fromtimestamp(
                stat.st_mtime, timezone.utc
            ).isoformat(),
        }

    def create(self) -> dict[str, Any]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        name = f"lokal-rag-{stamp}-{uuid.uuid4().hex[:8]}.zip"
        destination = self.config.backup_dir / name
        temporary_db = self.config.backup_dir / f".{stamp}-{uuid.uuid4().hex}.sqlite3"
        try:
            self.db.backup_to(temporary_db)
            manifest = {
                "format": "lokal-rag-backup",
                "version": 1,
                "created_at": utc_now(),
                "stats": self.db.stats(),
                "documents": self.db.list_documents(),
                "includes": {
                    "database": True,
                    "images": True,
                    "uploads": True,
                    "external_originals": False,
                },
            }
            with zipfile.ZipFile(
                destination, "x", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                archive.write(temporary_db, "rag.sqlite3")
                archive.writestr(
                    "manifest.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2),
                )
                for directory, prefix in (
                    (self.config.image_dir, "images"),
                    (self.config.upload_dir, "uploads"),
                ):
                    for path in sorted(directory.rglob("*")):
                        if path.is_file():
                            archive.write(
                                path,
                                f"{prefix}/{path.relative_to(directory).as_posix()}",
                            )
            return self._metadata(destination)
        finally:
            temporary_db.unlink(missing_ok=True)

    def list(self) -> list[dict[str, Any]]:
        files = sorted(
            self.config.backup_dir.glob("*.zip"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        return [self._metadata(path) for path in files]

    def get(self, name: str) -> Path | None:
        if not name or Path(name).name != name or not name.endswith(".zip"):
            return None
        candidate = (self.config.backup_dir / name).resolve()
        try:
            candidate.relative_to(self.config.backup_dir.resolve())
        except ValueError:
            return None
        return candidate if candidate.is_file() else None
