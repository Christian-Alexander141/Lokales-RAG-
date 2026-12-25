from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from lokal_rag.backup import BackupManager
from lokal_rag.config import AppConfig
from lokal_rag.engine import RAGEngine


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = AppConfig(data_dir=self.root / "data")
        self.config.ensure_dirs()
        self.engine = RAGEngine(self.config)
        self.manager = BackupManager(self.config, self.engine.db)
        source = self.root / "handbuch.txt"
        source.write_text("Das Handbuch beschreibt die Installation.", encoding="utf-8")
        self.engine.import_file(
            source, application="Handbuch", describe_images=False, use_ocr=False
        )
        (self.config.image_dir / "bild.png").write_bytes(b"fake-image-bytes")
        (self.config.upload_dir / "original.txt").write_text(
            "Original-Upload", encoding="utf-8"
        )

    def tearDown(self):
        self.engine.db.close()
        self.temp.cleanup()

    def test_create_contains_database_manifest_and_caches(self):
        metadata = self.manager.create()
        archive_path = self.config.backup_dir / metadata["name"]
        self.assertTrue(archive_path.is_file())
        self.assertGreater(metadata["size"], 0)
        with zipfile.ZipFile(archive_path) as archive:
            names = set(archive.namelist())
            self.assertIn("rag.sqlite3", names)
            self.assertIn("manifest.json", names)
            self.assertIn("images/bild.png", names)
            self.assertIn("uploads/original.txt", names)
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["format"], "lokal-rag-backup")
            self.assertEqual(manifest["version"], 1)
            self.assertFalse(manifest["includes"]["external_originals"])
            self.assertEqual(manifest["stats"]["documents"], 1)
            self.assertEqual(manifest["documents"][0]["application"], "Handbuch")
            self.assertEqual(archive.read("images/bild.png"), b"fake-image-bytes")
            database_copy = self.root / "copy.sqlite3"
            database_copy.write_bytes(archive.read("rag.sqlite3"))
        connection = sqlite3.connect(str(database_copy))
        try:
            count = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            title = connection.execute("SELECT name FROM documents").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1)
        self.assertEqual(title, "handbuch.txt")

    def test_list_and_get_validate_names(self):
        created = self.manager.create()
        listed = self.manager.list()
        self.assertEqual([item["name"] for item in listed], [created["name"]])
        found = self.manager.get(created["name"])
        self.assertIsNotNone(found)
        self.assertEqual(
            found.resolve(), (self.config.backup_dir / created["name"]).resolve()
        )
        for malicious in ("../secret.zip", "/etc/passwd", "..\\secret.zip", "rag.sqlite3", ""):
            self.assertIsNone(self.manager.get(malicious), malicious)
        self.assertIsNone(self.manager.get("missing.zip"))

    def test_external_originals_are_not_copied(self):
        outside = self.root / "extern.txt"
        outside.write_text("Externe Originaldatei", encoding="utf-8")
        self.engine.import_file(
            outside, application="Extern", describe_images=False, use_ocr=False
        )
        metadata = self.manager.create()
        with zipfile.ZipFile(self.config.backup_dir / metadata["name"]) as archive:
            self.assertNotIn("extern.txt", archive.namelist())
            self.assertFalse(
                any("extern" in name for name in archive.namelist())
            )


if __name__ == "__main__":
    unittest.main()
