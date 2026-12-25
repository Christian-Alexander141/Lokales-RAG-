from __future__ import annotations

import copy
import queue
import threading
import uuid
from pathlib import Path
from typing import Any, Iterable

from .database import utc_now
from .engine import ImportCancelled, RAGEngine

TERMINAL_STATES = {"completed", "failed", "cancelled"}


class ImportJobManager:
    """Serialize imports in one worker and expose thread-safe job snapshots."""

    def __init__(self, engine: RAGEngine):
        self.engine = engine
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._queue: queue.Queue[Any] = queue.Queue()
        self._closed = False
        self._worker = threading.Thread(
            target=self._work, name="lokal-rag-import-worker", daemon=True
        )
        self._worker.start()

    @staticmethod
    def _snapshot(job: dict[str, Any]) -> dict[str, Any]:
        return copy.deepcopy(job)

    def submit_import(
        self, paths: Iterable[str | Path], options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        candidates = self.engine.collect_import_paths(paths)
        job_id = uuid.uuid4().hex
        now = utc_now()
        job = {
            "id": job_id,
            "kind": "import",
            "status": "queued",
            "created_at": now,
            "updated_at": now,
            "total_files": len(candidates),
            "completed_files": 0,
            "current_index": 0,
            "current_file": "",
            "file_completed": 0,
            "file_total": 0,
            "progress": 0.0,
            "message": "In der Warteschlange",
            "results": [],
            "error": "",
            "cancel_requested": False,
        }
        with self._lock:
            if self._closed:
                raise RuntimeError("Die Import-Warteschlange wird beendet.")
            self._jobs[job_id] = job
        self._queue.put((job_id, candidates, dict(options or {})))
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return self._snapshot(job) if job else None

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(
                self._jobs.values(), key=lambda job: job["created_at"], reverse=True
            )
            return [self._snapshot(job) for job in jobs[:50]]

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            if job["status"] not in TERMINAL_STATES:
                job["cancel_requested"] = True
                job["updated_at"] = utc_now()
                if job["status"] == "queued":
                    job["status"] = "cancelled"
                    job["message"] = "Vor der Verarbeitung abgebrochen"
            return self._snapshot(job)

    def _cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return bool(
                self._closed or not job or job.get("cancel_requested")
            )

    def _apply_progress(self, job_id: str, event: dict[str, Any]) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            kind = event.get("event")
            total_files = max(1, int(job["total_files"]))
            if kind == "file_start":
                index = int(event.get("index", 0))
                job["current_index"] = index
                job["current_file"] = str(event.get("name") or event.get("path") or "")
                job["file_completed"] = 0
                job["file_total"] = 0
                job["message"] = f"Indexiere {job['current_file']}"
            elif kind == "file_progress":
                completed = max(0, int(event.get("completed", 0)))
                total = max(0, int(event.get("total", 0)))
                job["file_completed"] = completed
                job["file_total"] = total
                fraction = completed / total if total else 0.0
                index = int(job.get("current_index", 0))
                job["progress"] = min(
                    99.0, ((index + fraction) / total_files) * 100.0
                )
                job["message"] = (
                    f"{job['current_file']}: {completed}/{total or '?'} "
                    "Verarbeitungseinheiten"
                )
            elif kind == "file_done":
                index = int(event.get("index", 0))
                result = event.get("result") or {}
                job["results"].append(copy.deepcopy(result))
                job["completed_files"] = max(job["completed_files"], index + 1)
                job["progress"] = min(
                    99.0, ((index + 1) / total_files) * 100.0
                )
                job["current_file"] = ""
                job["message"] = f"{job['completed_files']}/{total_files} Dateien verarbeitet"
            job["updated_at"] = utc_now()

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                job_id, candidates, options = item
                with self._lock:
                    job = self._jobs.get(job_id)
                    if not job or job["status"] == "cancelled" or self._closed:
                        continue
                    job["status"] = "running"
                    job["message"] = "Import gestartet"
                    job["updated_at"] = utc_now()
                try:
                    results = self.engine.import_paths(
                        candidates,
                        progress=lambda event: self._apply_progress(job_id, event),
                        cancel_check=lambda: self._cancel_requested(job_id),
                        **options,
                    )
                    with self._lock:
                        job = self._jobs[job_id]
                        job["results"] = copy.deepcopy(results)
                        job["completed_files"] = len(results)
                        if job["cancel_requested"] or self._closed:
                            job["status"] = "cancelled"
                            job["message"] = "Import abgebrochen"
                        else:
                            job["status"] = "completed"
                            job["progress"] = 100.0
                            job["message"] = "Import abgeschlossen"
                        job["updated_at"] = utc_now()
                except ImportCancelled:
                    with self._lock:
                        job = self._jobs[job_id]
                        job["status"] = "cancelled"
                        job["message"] = "Import abgebrochen"
                        job["updated_at"] = utc_now()
                except Exception as exc:
                    with self._lock:
                        job = self._jobs[job_id]
                        job["status"] = "failed"
                        job["error"] = str(exc)
                        job["message"] = "Import fehlgeschlagen"
                        job["updated_at"] = utc_now()
            finally:
                self._queue.task_done()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for job in self._jobs.values():
                if job["status"] not in TERMINAL_STATES:
                    job["cancel_requested"] = True
                    if job["status"] == "queued":
                        job["status"] = "cancelled"
        self._queue.put(None)
        if self._worker.is_alive() and threading.current_thread() is not self._worker:
            self._worker.join(timeout=5)
