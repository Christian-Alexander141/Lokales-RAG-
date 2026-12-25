from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import re
import sys
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .backup import BackupManager
from .config import AppConfig
from .documents import DocumentError
from .engine import RAGEngine
from .folder_sync import FolderSyncService
from .jobs import ImportJobManager
from .providers import ProviderError

LOGGER = logging.getLogger("lokal_rag")


def resource_root(config: AppConfig) -> Path:
    """Locate the built React frontend in source, Docker and packaged builds."""
    if config.frontend_dir is not None:
        return config.frontend_dir
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root)
    return Path(__file__).resolve().parent.parent / "dist"


def _boolean(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on", "ja")


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value)]


class RAGRequestHandler(BaseHTTPRequestHandler):
    server_version = "LokalRAG/1.0"
    sys_version = ""
    engine: RAGEngine
    config: AppConfig
    jobs: ImportJobManager
    sync: FolderSyncService
    backups: BackupManager

    def log_message(self, fmt: str, *args: Any) -> None:
        LOGGER.info("%s - %s", self.client_address[0], fmt % args)

    def _headers(self, content_type: str, length: int, *, cache: bool = False) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "public, max-age=3600" if cache else "no-store")
        self.end_headers()

    def _bytes(self, value: bytes, content_type: str, *, cache: bool = False, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(value)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "public, max-age=3600" if cache else "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(value)

    def _json(self, value: Any, status: int = 200) -> None:
        self._bytes(
            json.dumps(value, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
            status=status,
        )

    def _error(self, message: str, status: int = 400) -> None:
        self._json({"error": message}, status=status)

    def _allowed_hosts(self) -> set[str]:
        return {
            "127.0.0.1", "localhost", "::1", self.config.host.lower()
        } | set(self.config.allowed_hosts)

    def _host_allowed(self) -> bool:
        try:
            hostname = urlsplit("//" + self.headers.get("Host", "")).hostname
        except ValueError:
            return False
        return bool(hostname and hostname.lower() in self._allowed_hosts())

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            # Non-browser clients such as curl do not send Origin. Browser
            # requests are restricted to the same local host and port below.
            return True
        try:
            origin_parts = urlsplit(origin)
            host_parts = urlsplit("//" + self.headers.get("Host", ""))
            origin_port = origin_parts.port or (443 if origin_parts.scheme == "https" else 80)
            host_port = host_parts.port or 80
        except ValueError:
            return False
        return (
            origin_parts.scheme in ("http", "https")
            and bool(origin_parts.hostname)
            and origin_parts.hostname.lower() in self._allowed_hosts()
            and origin_port == host_port
        )

    def _read_body(self, maximum: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Ungültige Content-Length.") from exc
        if length <= 0:
            raise ValueError("Der Anfrageinhalt fehlt.")
        if length > maximum:
            raise ValueError(f"Anfrage ist zu groß (maximal {maximum} Bytes).")
        return self.rfile.read(length)

    def _read_json(self) -> dict[str, Any]:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("Content-Type muss 'application/json' sein.")
        body = self._read_body(2 * 1024 * 1024)
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Ungültiges JSON in der Anfrage.") from exc
        if not isinstance(value, dict):
            raise ValueError("Die Anfrage muss ein JSON-Objekt sein.")
        return value

    def _read_multipart(self) -> tuple[dict[str, str], list[dict[str, Any]]]:
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type.lower():
            raise ValueError("Dateiupload benötigt multipart/form-data.")
        body = self._read_body(self.config.max_upload_bytes)
        message = BytesParser(policy=email_policy).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
            + body
        )
        if not message.is_multipart():
            raise ValueError("Ungültiger Multipart-Upload.")
        fields: dict[str, str] = {}
        files: list[dict[str, Any]] = []
        for part in message.iter_parts():
            if part.get_content_disposition() != "form-data":
                continue
            name = part.get_param("name", header="content-disposition")
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename is not None:
                files.append({"field": name or "files", "filename": filename, "data": payload})
            elif name:
                fields[str(name)] = payload.decode("utf-8", errors="replace")
        return fields, files

    def _options(self, values: dict[str, Any]) -> dict[str, Any]:
        return {
            "application": str(values.get("application", "")).strip(),
            "describe_images": _boolean(values.get("describe_images"), True),
            "use_ocr": _boolean(values.get("use_ocr"), True),
            "provider_name": str(values.get("provider", values.get("provider_name", "ollama"))),
            "vision_model": str(values.get("vision_model", "")).strip(),
            "embedding_model": str(values.get("embedding_model", "")).strip(),
            "ollama_url": str(values.get("ollama_url", "")).strip() or None,
            "hf_home": str(values.get("hf_home", "")).strip() or None,
            "skip_unchanged": _boolean(values.get("skip_unchanged"), False),
        }

    def _static(self, url_path: str) -> None:
        root = resource_root(self.config).absolute()
        if url_path in ("/", "/index.html"):
            allowed_root = root.resolve()
            candidate = (root / "index.html").resolve()
            cache = False
        elif url_path.startswith("/assets/"):
            allowed_root = (root / "assets").resolve()
            candidate = (allowed_root / url_path[len("/assets/"):]).resolve()
            cache = True
        else:
            self._error("Nicht gefunden.", 404)
            return
        try:
            candidate.relative_to(allowed_root)
        except ValueError:
            self._error("Ungültiger Dateipfad.", 403)
            return
        if not candidate.is_file():
            if url_path in ("/", "/index.html"):
                self._error(
                    "React-Frontend nicht gefunden. Bitte zuerst 'npm run build' ausführen.",
                    503,
                )
            else:
                self._error("Datei nicht gefunden.", 404)
            return
        content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        self._bytes(candidate.read_bytes(), content_type, cache=cache)

    def _get(self, parsed: Any) -> None:
        path = parsed.path
        query = parse_qs(parsed.query)
        if path in ("/", "/index.html") or path.startswith("/assets/"):
            self._static(path)
            return
        if path == "/favicon.ico":
            self._bytes(b"", "image/x-icon", status=204)
            return
        if path == "/api/health":
            self._json({
                "status": "ok",
                "application": "Lokales RAG",
                "stats": self.engine.stats(),
                "ollama_url": self.config.ollama_url,
            })
            return
        if path in ("/api/sync/status", "/api/sync/folders"):
            self._json({"status": self.sync.status()})
            return
        if path == "/api/backups":
            self._json({"backups": self.backups.list()})
            return
        backup_match = re.fullmatch(r"/api/backups/([^/]+)", path)
        if backup_match:
            backup_path = self.backups.get(unquote(backup_match.group(1)))
            if not backup_path:
                self._error("Sicherung nicht gefunden.", 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(backup_path.stat().st_size))
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{backup_path.name}"',
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                with backup_path.open("rb") as handle:
                    for block in iter(lambda: handle.read(1024 * 1024), b""):
                        self.wfile.write(block)
            return
        if path == "/api/jobs":
            self._json({"jobs": self.jobs.list_jobs()})
            return
        job_match = re.fullmatch(r"/api/jobs/([a-f0-9]+)", path)
        if job_match:
            job = self.jobs.get_job(job_match.group(1))
            if not job:
                self._error("Job nicht gefunden.", 404)
            else:
                self._json({"job": job})
            return
        if path == "/api/models":
            provider_name = query.get("provider", ["ollama"])[0]
            ollama_url = query.get("ollama_url", [None])[0]
            hf_home = query.get("hf_home", [None])[0]
            provider = self.engine.providers.get(
                provider_name, ollama_url=ollama_url, hf_home=hf_home
            )
            self._json({"provider": provider_name, "models": provider.list_models()})
            return
        if path == "/api/documents":
            self._json({
                "documents": self.engine.documents(),
                "applications": self.engine.applications(),
                "stats": self.engine.stats(),
            })
            return
        if path == "/api/settings":
            self._json({"settings": self.engine.db.get_settings()})
            return
        image_match = re.fullmatch(r"/api/images/(\d+)", path)
        if image_match:
            image = self.engine.db.get_image(int(image_match.group(1)))
            if not image:
                self._error("Bild nicht gefunden.", 404)
                return
            image_path = Path(image["path"])
            if not image_path.is_file():
                self._error("Bilddatei nicht gefunden.", 404)
                return
            self._bytes(
                image_path.read_bytes(),
                image.get("mime_type") or "application/octet-stream",
                cache=True,
            )
            return
        document_match = re.fullmatch(r"/api/documents/(\d+)/file", path)
        if document_match:
            document = self.engine.db.get_document(int(document_match.group(1)))
            if not document or not Path(document["path"]).is_file():
                self._error("Dokument nicht gefunden.", 404)
                return
            file_path = Path(document["path"])
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(str(file_path))[0] or "application/octet-stream")
            self.send_header("Content-Length", str(file_path.stat().st_size))
            download_name = file_path.name.replace('"', "'").replace("\r", "_").replace("\n", "_")
            self.send_header("Content-Disposition", f'inline; filename="{download_name}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                with file_path.open("rb") as handle:
                    for block in iter(lambda: handle.read(1024 * 1024), b""):
                        self.wfile.write(block)
            return
        self._error("API-Endpunkt nicht gefunden.", 404)

    def _store_uploads(self, files: list[dict[str, Any]]) -> list[Path]:
        saved_paths: list[Path] = []
        for upload in files:
            # Only the basename is used; client-side paths must not escape upload_dir.
            raw_filename = str(upload["filename"]).replace("\\", "/")
            filename = Path(raw_filename).name.replace("\r", "_").replace("\n", "_") or "upload"
            target = self.config.upload_dir / filename
            if target.exists():
                stem, suffix = target.stem, target.suffix
                number = 1
                while target.exists():
                    target = self.config.upload_dir / f"{stem}-{number}{suffix}"
                    number += 1
            target.write_bytes(upload["data"])
            saved_paths.append(target)
        return saved_paths

    def _post(self, parsed: Any) -> None:
        path = parsed.path
        if path == "/api/backups":
            self._json({"backup": self.backups.create()}, status=201)
            return
        if path == "/api/sync/folders":
            values = self._read_json()
            folder = str(values.get("path") or "").strip()
            if not folder:
                raise ValueError("Bitte einen Ordnerpfad angeben.")
            status = self.sync.add_folder(
                folder, self._options(values), auto=_boolean(values.get("auto"), False)
            )
            self._json({"status": status}, status=201)
            return
        if path == "/api/sync/folders/remove":
            values = self._read_json()
            folder = str(values.get("path") or "").strip()
            if not folder:
                raise ValueError("Bitte einen Ordnerpfad angeben.")
            self._json({"status": self.sync.remove_folder(folder)})
            return
        if path == "/api/sync/scan":
            values = self._read_json()
            folder = str(values.get("path") or "").strip() or None
            self._json({"status": self.sync.start_scan(folder)}, status=202)
            return
        if path == "/api/jobs/import":
            values = self._read_json()
            paths = _string_list(values.get("paths"))
            if not paths:
                raise ValueError("Mindestens einen lokalen Dateipfad oder Ordner angeben.")
            job = self.jobs.submit_import(paths, self._options(values))
            self._json({"job": job}, status=202)
            return
        cancel_match = re.fullmatch(r"/api/jobs/([a-f0-9]+)/cancel", path)
        if cancel_match:
            job = self.jobs.cancel(cancel_match.group(1))
            if not job:
                self._error("Job nicht gefunden.", 404)
            else:
                self._json({"job": job})
            return
        if path == "/api/documents/import":
            values = self._read_json()
            paths = _string_list(values.get("paths"))
            if not paths:
                raise ValueError("Mindestens einen lokalen Dateipfad oder Ordner angeben.")
            results = self.engine.import_paths(paths, **self._options(values))
            self._json({
                "results": results,
                "documents": self.engine.documents(),
                "stats": self.engine.stats(),
            })
            return
        if path == "/api/jobs/upload":
            fields, files = self._read_multipart()
            if not files:
                raise ValueError("Keine Dateien ausgewählt.")
            saved_paths = self._store_uploads(files)
            job = self.jobs.submit_import(saved_paths, self._options(fields))
            self._json({"job": job}, status=202)
            return
        if path == "/api/documents/upload":
            fields, files = self._read_multipart()
            if not files:
                raise ValueError("Keine Dateien ausgewählt.")
            values: dict[str, Any] = dict(fields)
            saved_paths = self._store_uploads(files)
            results = self.engine.import_paths(saved_paths, **self._options(values))
            self._json({
                "results": results,
                "documents": self.engine.documents(),
                "stats": self.engine.stats(),
            })
            return
        if path == "/api/ask":
            values = self._read_json()
            options = self._options(values)
            raw_document_ids = values.get("document_ids")
            document_ids = None
            if raw_document_ids is not None:
                if isinstance(raw_document_ids, str):
                    raw_document_ids = [
                        item.strip() for item in raw_document_ids.split(",") if item.strip()
                    ]
                elif not isinstance(raw_document_ids, (list, tuple)):
                    raw_document_ids = [raw_document_ids]
                try:
                    document_ids = [int(value) for value in raw_document_ids]
                except (TypeError, ValueError) as exc:
                    raise ValueError("document_ids muss eine Liste von Ganzzahlen sein.") from exc
            raw_top_k = values.get("top_k", 6)
            if raw_top_k is None or raw_top_k == "":
                raw_top_k = 6
            try:
                top_k = int(raw_top_k)
            except (TypeError, ValueError) as exc:
                raise ValueError("top_k muss eine Ganzzahl sein.") from exc
            result = self.engine.ask(
                str(values.get("question") or ""),
                application=options["application"] or None,
                document_ids=document_ids,
                top_k=top_k,
                provider_name=options["provider_name"],
                model=str(values.get("model") or "").strip(),
                embedding_model=options["embedding_model"],
                ollama_url=options["ollama_url"],
                hf_home=options["hf_home"],
            )
            self._json(result)
            return
        if path == "/api/settings":
            values = self._read_json()
            allowed = {"provider", "model", "vision_model", "embedding_model", "ollama_url", "hf_home"}
            for key in allowed:
                if key in values:
                    self.engine.db.set_setting(key, str(values[key]))
            self._json({"settings": self.engine.db.get_settings()})
            return
        self._error("API-Endpunkt nicht gefunden.", 404)

    def _delete(self, parsed: Any) -> None:
        match = re.fullmatch(r"/api/documents/(\d+)", parsed.path)
        if not match:
            self._error("API-Endpunkt nicht gefunden.", 404)
            return
        document_id = int(match.group(1))
        if not self.engine.db.get_document(document_id):
            self._error("Dokument nicht gefunden.", 404)
            return
        self.engine.delete_document(document_id)
        self._json({"ok": True, "stats": self.engine.stats()})

    def _dispatch(self, callback: Any, parsed: Any) -> None:
        if not self._host_allowed():
            self._error("Ungültiger oder nicht lokaler Host-Header.", 403)
            return
        if self.command in ("POST", "DELETE") and not self._origin_allowed():
            self._error("Cross-Origin-Anfrage abgelehnt.", 403)
            return
        try:
            callback(parsed)
        except (ValueError, DocumentError) as exc:
            self._error(str(exc), 400)
        except ProviderError as exc:
            self._error(str(exc), 503)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            LOGGER.exception("Unbehandelter Fehler bei %s", self.path)
            self._error("Interner Serverfehler. Details stehen im lokalen Log.", 500)

    def do_GET(self) -> None:
        self._dispatch(self._get, urlsplit(self.path))

    def do_HEAD(self) -> None:
        self._dispatch(self._get, urlsplit(self.path))

    def do_POST(self) -> None:
        self._dispatch(self._post, urlsplit(self.path))

    def do_DELETE(self) -> None:
        self._dispatch(self._delete, urlsplit(self.path))


class LocalRAGServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_close(self) -> None:
        sync = getattr(self, "sync", None)
        if sync:
            sync.close()
        jobs = getattr(self, "jobs", None)
        if jobs:
            jobs.close()
        super().server_close()


def create_server(config: AppConfig | None = None, engine: RAGEngine | None = None) -> LocalRAGServer:
    config = config or AppConfig.from_env()
    config.ensure_dirs()
    engine = engine or RAGEngine(config)
    jobs = ImportJobManager(engine)
    sync = FolderSyncService(config, engine, jobs)
    backups = BackupManager(config, engine.db)
    handler = type(
        "BoundRAGRequestHandler",
        (RAGRequestHandler,),
        {
            "engine": engine,
            "config": config,
            "jobs": jobs,
            "sync": sync,
            "backups": backups,
        },
    )
    httpd = LocalRAGServer((config.host, config.port), handler)
    httpd.engine = engine
    httpd.config = config
    httpd.jobs = jobs
    httpd.sync = sync
    httpd.backups = backups
    return httpd


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Lokaler RAG-Server")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--data-dir", default=None)
    args = parser.parse_args(argv)
    config = AppConfig.from_env()
    if args.host is not None:
        config.host = args.host
    if args.port is not None:
        config.port = args.port
    if args.data_dir is not None:
        config.data_dir = Path(args.data_dir).expanduser().absolute()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    server = create_server(config)
    print(f"Lokales RAG: http://{config.host}:{server.server_address[1]}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.engine.db.close()


if __name__ == "__main__":
    main()
