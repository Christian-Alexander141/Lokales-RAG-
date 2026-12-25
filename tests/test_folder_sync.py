from __future__ import annotations

import copy
import tempfile
import threading
import time
import unittest
from pathlib import Path

from lokal_rag.config import AppConfig
from lokal_rag.engine import RAGEngine
from lokal_rag.folder_sync import FolderSyncService


class RecordingJobs:
    def __init__(self, engine):
        self.engine = engine
        self.submissions = []
        self.submitted = threading.Event()

    def submit_import(self, paths, options):
        paths = list(paths)
        self.submissions.append((paths, copy.deepcopy(options)))
        self.submitted.set()
        results = self.engine.import_paths(paths, **options)
        return {"id": str(len(self.submissions)), "results": results}


class FolderSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.engine = RAGEngine(AppConfig(data_dir=self.root / "data"))
        self.jobs = RecordingJobs(self.engine)
        self.service = FolderSyncService(
            self.engine.config, self.engine, self.jobs, interval_seconds=3600
        )
        self.folder = self.root / "watched"
        self.folder.mkdir()

    def tearDown(self):
        self.service.close()
        self.engine.db.close()
        self.temp.cleanup()

    def options(self):
        return {"application": "Watch", "describe_images": False, "use_ocr": False}

    def test_manual_sync_is_incremental_and_never_deletes(self):
        first = self.folder / "first.txt"
        second = self.folder / "second.md"
        first.write_text("Erste Version", encoding="utf-8")
        second.write_text("Zweite Datei", encoding="utf-8")
        self.service.add_folder(self.folder, self.options(), auto=False)
        self.service.scan_all()
        self.assertEqual(len(self.jobs.submissions), 1)
        self.assertEqual(len(self.jobs.submissions[0][0]), 2)
        self.assertFalse(self.service.status()["automatic_enabled"])

        self.service.scan_all()
        self.assertEqual(len(self.jobs.submissions), 1)

        first.write_text("Geänderte Version mit neuem Inhalt", encoding="utf-8")
        self.service.scan_all()
        self.assertEqual(len(self.jobs.submissions), 2)
        self.assertEqual(self.jobs.submissions[1][0], [first])

        first.unlink()
        self.service.scan_all()
        self.assertEqual(len(self.jobs.submissions), 2)
        self.assertIsNotNone(self.engine.db.get_document_by_path(str(first)))

    def test_automatic_mode_is_explicit_and_runs(self):
        source = self.folder / "auto.txt"
        source.write_text("Automatischer Import", encoding="utf-8")
        self.service.interval_seconds = 0.05
        self.service.add_folder(self.folder, self.options(), auto=True)
        self.assertTrue(self.jobs.submitted.wait(5))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not self.jobs.submissions:
            time.sleep(0.02)
        self.assertTrue(self.jobs.submissions)
        status = self.service.status()
        self.assertTrue(status["automatic_enabled"])
        self.assertTrue(status["worker_running"])

    def test_folder_configuration_is_persisted(self):
        self.service.add_folder(self.folder, self.options(), auto=False)
        self.assertIn(str(self.folder), self.engine.db.get_setting("sync_folders"))
        restored = FolderSyncService(
            self.engine.config, self.engine, self.jobs, interval_seconds=3600
        )
        try:
            self.assertEqual(len(restored.status()["folders"]), 1)
            self.assertFalse(restored.status()["automatic_enabled"])
        finally:
            restored.close()


if __name__ == "__main__":
    unittest.main()
