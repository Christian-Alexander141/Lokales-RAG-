from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

from .config import AppConfig
from .database import utc_now
from .documents import SUPPORTED_SUFFIXES, file_sha256
from .engine import RAGEngine
from .jobs import ImportJobManager


class FolderSyncService:
    """Incrementally submit changed folder files to the import queue.

    Folders are manual by default. Automatic polling starts only for folders
    explicitly created with ``auto=True``. Deleted files are never removed from
    the index by this service.
    """

    def __init__(
        self,
        config: AppConfig,
        engine: RAGEngine,
        jobs: ImportJobManager,
        interval_seconds: float = 10.0,
    ):
        self.config = config
        self.engine = engine
        self.db = engine.db
        self.jobs = jobs
        self.interval_seconds = max(0.05, float(interval_seconds))
        self._lock = threading.RLock()
        self._scan_lock = threading.Lock()
        self._folders: dict[str, dict[str, Any]] = {}
        self._fingerprints: dict[str, tuple[int, int, str]] = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None
        self._manual_thread: threading.Thread | None = None
        self._closed = False
        self._scanning = False
        self._last_scan = ""
        self._last_error = ""
        self._last_submitted = 0
        self._load_folders()
        with self._lock:
            self._ensure_worker_locked()

    def _load_folders(self) -> None:
        try:
            raw = json.loads(self.db.get_setting("sync_folders", "[]"))
        except (TypeError, json.JSONDecodeError):
            raw = []
        if not isinstance(raw, list):
            return
        for item in raw:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            path = str(Path(str(item["path"])).expanduser().absolute())
            options = item.get("options") if isinstance(item.get("options"), dict) else {}
            options = dict(options)
            options["application"] = str(item.get("application", options.get("application", "")))
            options["skip_unchanged"] = True
            self._folders[path] = {
                "path": path,
                "application": str(item.get("application", "")),
                "auto": bool(item.get("auto", False)),
                "options": options,
            }

    def _persist_locked(self) -> None:
        value = json.dumps(list(self._folders.values()), ensure_ascii=False, default=str)
        self.db.set_setting("sync_folders", value)

    def _ensure_worker_locked(self) -> None:
        if self._closed or not any(folder["auto"] for folder in self._folders.values()):
            return
        if self._worker and self._worker.is_alive():
            return
        self._stop.clear()
        self._worker = threading.Thread(
            target=self._automatic_loop, name="lokal-rag-folder-sync", daemon=True
        )
        self._worker.start()
        self._wake.set()

    def add_folder(
        self, path: str | Path, options: dict[str, Any], auto: bool = False
    ) -> dict[str, Any]:
        folder = Path(path).expanduser().absolute()
        if not folder.is_dir():
            raise ValueError(f"Ordner nicht gefunden: {folder}")
        key = str(folder)
        normalized_options = dict(options)
        normalized_options["application"] = str(
            normalized_options.get("application", "")
        ).strip()
        normalized_options["skip_unchanged"] = True
        with self._lock:
            if self._closed:
                raise RuntimeError("Die Ordner-Synchronisation wird beendet.")
            if key in self._folders:
                raise ValueError("Dieser Ordner ist bereits registriert.")
            self._folders[key] = {
                "path": key,
                "application": normalized_options["application"],
                "auto": bool(auto),
                "options": normalized_options,
            }
            self._persist_locked()
            self._ensure_worker_locked()
            return self.status()

    def remove_folder(self, path: str | Path) -> dict[str, Any]:
        key = str(Path(path).expanduser().absolute())
        with self._lock:
            if key not in self._folders:
                raise ValueError("Ordner ist nicht registriert.")
            del self._folders[key]
            self._fingerprints = {
                name: value for name, value in self._fingerprints.items()
                if not self._is_relative_to(Path(name), Path(key))
            }
            self._persist_locked()
            self._wake.set()
            return self.status()

    @staticmethod
    def _is_relative_to(path: Path, parent: Path) -> bool:
        try:
            path.relative_to(parent)
            return True
        except ValueError:
            return False

    def _ignored(self, path: Path, folder: Path) -> bool:
        if path.is_symlink() or self._is_relative_to(path, self.config.data_dir):
            return True
        try:
            relative = path.relative_to(folder)
        except ValueError:
            return True
        return any(
            part.startswith(".") or part in {"node_modules", "__pycache__"}
            for part in relative.parts
        )

    def _files(self, folder: Path) -> list[Path]:
        if not folder.is_dir():
            return []
        return sorted(
            path for path in folder.rglob("*")
            if path.is_file()
            and path.suffix.lower() in SUPPORTED_SUFFIXES
            and not self._ignored(path, folder)
        )

    def status(self) -> dict[str, Any]:
        with self._lock:
            automatic = any(folder["auto"] for folder in self._folders.values())
            return {
                "folders": copy.deepcopy(list(self._folders.values())),
                "automatic_enabled": automatic,
                "worker_running": bool(
                    automatic and self._worker and self._worker.is_alive()
                ),
                "scanning": self._scanning,
                "last_scan": self._last_scan,
                "last_error": self._last_error,
                "last_submitted": self._last_submitted,
                "interval_seconds": self.interval_seconds,
            }

    def start_scan(self, path: str | Path | None = None) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("Die Ordner-Synchronisation wird beendet.")
            selected = str(Path(path).expanduser().absolute()) if path else None
            if selected and selected not in self._folders:
                raise ValueError("Ordner ist nicht registriert.")
            if self._manual_thread and self._manual_thread.is_alive():
                return self.status()
            self._manual_thread = threading.Thread(
                target=self._manual_scan,
                args=(selected,),
                name="lokal-rag-manual-sync",
                daemon=True,
            )
            self._manual_thread.start()
            return self.status()

    def _manual_scan(self, path: str | None) -> None:
        try:
            self.scan_all(path)
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)

    def scan_all(self, path: str | Path | None = None, auto_only: bool = False) -> dict[str, Any]:
        selected_path = str(Path(path).expanduser().absolute()) if path else None
        with self._lock:
            if selected_path and selected_path not in self._folders:
                raise ValueError("Ordner ist nicht registriert.")
        if not self._scan_lock.acquire(blocking=False):
            return self.status()
        with self._lock:
            self._scanning = True
            self._last_error = ""
            self._last_submitted = 0
        try:
            with self._lock:
                folders = [
                    copy.deepcopy(folder) for folder in self._folders.values()
                    if (not selected_path or folder["path"] == selected_path)
                    and (not auto_only or folder["auto"])
                ]
            for folder in folders:
                self._scan_folder(folder)
            return self.status()
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            return self.status()
        finally:
            with self._lock:
                self._scanning = False
                self._last_scan = utc_now()
            self._scan_lock.release()

    def _scan_folder(self, folder: dict[str, Any]) -> None:
        root = Path(folder["path"])
        changed: list[Path] = []
        changed_fingerprints: dict[str, tuple[int, int, str]] = {}
        for path in self._files(root):
            key = str(path)
            try:
                stat = path.stat()
                stat_signature = (stat.st_mtime_ns, stat.st_size)
                existing = self.db.get_document_by_path(key)
                application = str(folder["options"].get("application", ""))
                with self._lock:
                    previous = self._fingerprints.get(key)
                if (
                    previous
                    and previous[:2] == stat_signature
                    and existing
                    and existing.get("sha256") == previous[2]
                    and existing.get("application", "") == application
                ):
                    continue
                digest = file_sha256(path)
                fingerprint = (*stat_signature, digest)
                if (
                    existing
                    and existing.get("sha256") == digest
                    and existing.get("application", "") == application
                ):
                    with self._lock:
                        self._fingerprints[key] = fingerprint
                    continue
                changed.append(path)
                changed_fingerprints[key] = fingerprint
            except (OSError, ValueError) as exc:
                with self._lock:
                    self._last_error = f"{path}: {exc}"
        if not changed:
            return
        try:
            self.jobs.submit_import(changed, folder["options"])
            with self._lock:
                self._fingerprints.update(changed_fingerprints)
                self._last_submitted += len(changed)
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)

    def _automatic_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self.interval_seconds)
            self._wake.clear()
            if self._stop.is_set():
                break
            with self._lock:
                if self._closed:
                    break
                if not any(
                    folder["auto"] for folder in self._folders.values()
                ):
                    # No automatic folders left: exit so the worker does not
                    # wake up forever. _ensure_worker_locked restarts it.
                    self._worker = None
                    break
            self.scan_all(auto_only=True)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop.set()
            self._wake.set()
        current = threading.current_thread()
        for thread in (self._worker, self._manual_thread):
            if thread and thread.is_alive() and thread is not current:
                thread.join(timeout=5)
