from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from lokal_rag.config import AppConfig
from lokal_rag.server import create_server


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.frontend = self.root / "frontend"
        (self.frontend / "assets").mkdir(parents=True)
        (self.frontend / "index.html").write_text(
            '<div id="react-root">Lokales RAG</div>', encoding="utf-8"
        )
        (self.frontend / "assets" / "index.js").write_text(
            'console.log("react");', encoding="utf-8"
        )
        self.config = AppConfig(
            data_dir=self.root / "data", port=0, frontend_dir=self.frontend
        )
        self.server = create_server(self.config)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.engine.db.close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def request(self, path, method="GET", payload=None, content_type="application/json", extra_headers=None):
        data = None
        headers = dict(extra_headers or {})
        if payload is not None:
            data = json.dumps(payload).encode("utf-8") if content_type == "application/json" else payload
            headers["Content-Type"] = content_type
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.headers, response.read()

    def test_static_health_import_and_ask(self):
        status, _, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Lokales RAG", body)
        status, _, body = self.request("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "ok")
        source = self.root / "handbuch.txt"
        source.write_text("Die Anwendung Nova speichert Projekte lokal.", encoding="utf-8")
        status, _, body = self.request("/api/documents/import", "POST", {
            "paths": [str(source)], "application": "Nova",
            "describe_images": False, "use_ocr": False,
        })
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["results"][0]["ok"])
        status, _, body = self.request("/api/ask", "POST", {
            "question": "Wo speichert Nova Projekte?", "application": "Nova", "model": "",
        })
        result = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(result["mode"], "retrieval_only")
        self.assertEqual(result["sources"][0]["application"], "Nova")
        status, _, body = self.request("/api/ask", "POST", {
            "question": "Wo speichert Nova Projekte?", "application": "Nova",
            "model": "", "top_k": None, "document_ids": "1",
        })
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["sources"][0]["document_id"], 1)

    def test_multipart_upload(self):
        boundary = "----lokal-rag-unit-test"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"application\"\r\n\r\nUploadApp\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"describe_images\"\r\n\r\nfalse\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"use_ocr\"\r\n\r\nfalse\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"notiz.txt\"\r\n"
            "Content-Type: text/plain\r\n\r\nEin lokaler Upload-Text.\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        status, _, response = self.request(
            "/api/documents/upload", "POST", body,
            f"multipart/form-data; boundary={boundary}",
        )
        self.assertEqual(status, 200)
        result = json.loads(response)["results"][0]
        self.assertTrue(result["ok"])
        self.assertEqual(result["application"], "UploadApp")

    def test_async_job_endpoint(self):
        source = self.root / "async.txt"
        source.write_text("Asynchroner Indextext", encoding="utf-8")
        status, _, body = self.request("/api/jobs/import", "POST", {
            "paths": [str(source)], "application": "Async",
            "describe_images": False, "use_ocr": False,
        })
        self.assertEqual(status, 202)
        job_id = json.loads(body)["job"]["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            _, _, body = self.request(f"/api/jobs/{job_id}")
            job = json.loads(body)["job"]
            if job["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.03)
        self.assertEqual(job["status"], "completed", job)
        self.assertEqual(job["progress"], 100.0)
        self.assertTrue(job["results"][0]["ok"])

    def test_host_origin_and_json_content_type_are_validated(self):
        with self.assertRaises(urllib.error.HTTPError) as host_error:
            self.request("/api/health", extra_headers={"Host": "evil.example"})
        self.assertEqual(host_error.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as origin_error:
            self.request(
                "/api/ask", "POST", {"question": "nicht ausführen"},
                extra_headers={"Origin": "https://evil.example"},
            )
        self.assertEqual(origin_error.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as type_error:
            self.request(
                "/api/ask", "POST", '{"question":"nicht ausführen"}'.encode("utf-8"),
                "text/plain",
            )
        self.assertEqual(type_error.exception.code, 400)
    def test_explicit_allowed_host(self):
        self.config.allowed_hosts = ("rag.local",)
        status, _, _ = self.request("/api/health", extra_headers={"Host": "rag.local"})
        self.assertEqual(status, 200)

    def test_backup_api_create_list_and_download(self):
        status, _, body = self.request("/api/backups", "POST", {})
        self.assertEqual(status, 201)
        name = json.loads(body)["backup"]["name"]
        status, _, body = self.request("/api/backups")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["backups"][0]["name"], name)
        status, headers, body = self.request(f"/api/backups/{name}")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(body[:2], b"PK")
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.request("/api/backups/missing.zip")
        self.assertEqual(missing.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError) as traversal:
            self.request("/api/backups/..%2F..%2Fsecret.zip")
        self.assertEqual(traversal.exception.code, 404)

    def test_sync_folder_api(self):
        watched = self.root / "watched"
        watched.mkdir()
        (watched / "notiz.txt").write_text("Sync-Text", encoding="utf-8")
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.request(
                "/api/sync/folders", "POST", {"path": str(self.root / "gibt-es-nicht")}
            )
        self.assertEqual(missing.exception.code, 400)
        status, _, body = self.request("/api/sync/folders", "POST", {
            "path": str(watched), "application": "SyncApp",
            "describe_images": False, "use_ocr": False, "auto": False,
        })
        self.assertEqual(status, 201)
        self.assertEqual(len(json.loads(body)["status"]["folders"]), 1)
        with self.assertRaises(urllib.error.HTTPError) as unknown_scan:
            self.request("/api/sync/scan", "POST", {"path": str(self.root)})
        self.assertEqual(unknown_scan.exception.code, 400)
        status, _, body = self.request("/api/sync/scan", "POST", {"path": str(watched)})
        self.assertEqual(status, 202)
        documents = []
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            _, _, body = self.request("/api/documents")
            documents = json.loads(body)["documents"]
            if documents:
                break
            time.sleep(0.05)
        self.assertEqual(documents[0]["application"], "SyncApp")
        status, _, body = self.request(
            "/api/sync/folders/remove", "POST", {"path": str(watched)}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"]["folders"], [])
    def test_react_assets_are_served_from_frontend_dist(self):
        status, _, body = self.request("/assets/index.js")
        self.assertEqual(status, 200)
        self.assertIn(b"react", body)
        with self.assertRaises(urllib.error.HTTPError) as traversal:
            self.request("/assets/../server.py")
        self.assertIn(traversal.exception.code, (403, 404))
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.request("/assets/missing.js")
        self.assertEqual(missing.exception.code, 404)

    def test_missing_frontend_has_build_hint(self):
        self.config.frontend_dir = self.root / "not-built"
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.request("/")
        self.assertEqual(missing.exception.code, 503)
        self.assertIn(b"npm run build", missing.exception.read())


if __name__ == "__main__":
    unittest.main()
