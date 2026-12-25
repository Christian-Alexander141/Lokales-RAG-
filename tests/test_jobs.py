from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from lokal_rag.config import AppConfig
from lokal_rag.engine import ImportCancelled, RAGEngine
from lokal_rag.jobs import ImportJobManager


class JobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.engine = RAGEngine(AppConfig(data_dir=self.root / "data"))
        self.jobs = ImportJobManager(self.engine)

    def tearDown(self):
        self.jobs.close()
        self.engine.db.close()
        self.temp.cleanup()

    def wait_for(self, job_id, states=("completed", "failed", "cancelled"), timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.jobs.get_job(job_id)
            if job["status"] in states:
                return job
            time.sleep(0.02)
        self.fail(f"Job {job_id} did not finish: {self.jobs.get_job(job_id)}")

    def options(self):
        return {"application": "Jobs", "describe_images": False, "use_ocr": False}

    def test_job_completes_with_results_and_progress(self):
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("Erster Importtext", encoding="utf-8")
        second.write_text("Zweiter Importtext", encoding="utf-8")
        submitted = self.jobs.submit_import([first, second], self.options())
        self.assertEqual(submitted["status"], "queued")
        job = self.wait_for(submitted["id"])
        self.assertEqual(job["status"], "completed", job)
        self.assertEqual(job["progress"], 100.0)
        self.assertEqual(job["completed_files"], 2)
        self.assertEqual(len(job["results"]), 2)
        self.assertTrue(all(result["ok"] for result in job["results"]))

    def test_running_job_can_be_cancelled(self):
        started = threading.Event()
        original_import = self.engine.import_file

        def slow_import(*args, **kwargs):
            started.set()
            cancel_check = kwargs.get("cancel_check")
            while not cancel_check or not cancel_check():
                time.sleep(0.01)
            raise ImportCancelled("Testabbruch")

        self.engine.import_file = slow_import
        source = self.root / "slow.txt"
        source.write_text("Langsamer Import", encoding="utf-8")
        submitted = self.jobs.submit_import([source], self.options())
        self.assertTrue(started.wait(5))
        self.jobs.cancel(submitted["id"])
        job = self.wait_for(submitted["id"], states=("cancelled",))
        self.assertEqual(job["status"], "cancelled")
        self.engine.import_file = original_import

    def test_queued_job_can_be_cancelled(self):
        started = threading.Event()
        release = threading.Event()
        original_import = self.engine.import_file

        def blocking_import(*args, **kwargs):
            started.set()
            release.wait(5)
            return original_import(*args, **kwargs)

        self.engine.import_file = blocking_import
        first = self.root / "blocking.txt"
        second = self.root / "queued.txt"
        first.write_text("Blockierend", encoding="utf-8")
        second.write_text("Wartend", encoding="utf-8")
        first_job = self.jobs.submit_import([first], self.options())
        self.assertTrue(started.wait(5))
        second_job = self.jobs.submit_import([second], self.options())
        cancelled = self.jobs.cancel(second_job["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        release.set()
        self.assertEqual(self.wait_for(first_job["id"])["status"], "completed")
        self.assertEqual(self.jobs.get_job(second_job["id"])["status"], "cancelled")
        self.engine.import_file = original_import


if __name__ == "__main__":
    unittest.main()
