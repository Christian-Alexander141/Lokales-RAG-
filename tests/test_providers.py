from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lokal_rag.providers import (
    HuggingFaceProvider, OllamaProvider, ProviderError, has_vision_marker,
)


class FakeOllamaHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, value):
        body = json.dumps(value).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tags":
            self._json({"models": [
                {"name": "llama3.2", "size": 1024, "details": {"families": ["llama"]}},
                {"name": "llama3.2-vision", "size": 2048, "details": {"families": ["llama", "vision"]}},
                {"name": "gpt-oss:120b-cloud", "remote_model": "gpt-oss:120b", "details": {}},
            ]})
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        if self.path == "/api/chat":
            self._json({"message": {"content": "lokale Modellantwort", "model": payload["model"]}})
        elif self.path == "/api/embed":
            self._json({"embeddings": [[1.0, 0.0] for _ in payload["input"]]})
        elif self.path == "/api/embeddings":
            self._json({"embedding": [0.0, 1.0]})
        else:
            self.send_error(404)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllamaHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_ollama_model_list_chat_and_embeddings(self):
        provider = OllamaProvider(self.url)
        models = provider.list_models()
        self.assertEqual(len(models), 3)
        self.assertTrue(next(model for model in models if model["id"].endswith("vision"))["vision"])
        cloud = next(model for model in models if model["id"].endswith("-cloud"))
        self.assertFalse(cloud["local"])
        with self.assertRaises(ProviderError):
            provider.chat(cloud["id"], [{"role": "user", "content": "nicht senden"}])
        answer = provider.chat("llama3.2", [{"role": "user", "content": "Frage"}])
        self.assertEqual(answer, "lokale Modellantwort")
        self.assertEqual(provider.embed("embed", ["eins", "zwei"]), [[1.0, 0.0], [1.0, 0.0]])

    def test_common_vision_model_names_are_detected(self):
        self.assertTrue(has_vision_marker("Qwen/Qwen2-VL-7B-Instruct"))
        self.assertTrue(has_vision_marker("moondream/moondream2"))
        self.assertFalse(has_vision_marker("acme/text-only"))

    def test_huggingface_cache_listing_is_local(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            (cache / "hub" / "models--acme--lokal-model").mkdir(parents=True)
            (cache / "hub" / "models--llava-hf--llava-1.5-7b-hf").mkdir(parents=True)
            provider = HuggingFaceProvider(cache)
            models = provider.list_models()
            self.assertIn("acme/lokal-model", [model["id"] for model in models])
            vision = next(model for model in models if model["id"].startswith("llava-hf/"))
            self.assertTrue(vision["vision"])


if __name__ == "__main__":
    unittest.main()
