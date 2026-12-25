from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "Lokales RAG"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


def default_data_dir() -> Path:
    """Return a per-user data directory, never a directory inside the repo."""
    configured = os.environ.get("LOKAL_RAG_DATA_DIR")
    if configured:
        return Path(configured).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        return base / "LokalesRAG"
    base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / "lokal-rag"


@dataclass
class AppConfig:
    data_dir: Path = field(default_factory=default_data_dir)
    host: str = "127.0.0.1"
    port: int = 8765
    ollama_url: str = DEFAULT_OLLAMA_URL
    max_upload_bytes: int = 512 * 1024 * 1024
    frontend_dir: Path | None = None
    allowed_hosts: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_env(cls) -> "AppConfig":
        return cls(
            data_dir=default_data_dir(),
            host=os.environ.get("LOKAL_RAG_HOST", "127.0.0.1"),
            port=int(os.environ.get("LOKAL_RAG_PORT", "8765")),
            ollama_url=os.environ.get("OLLAMA_HOST", DEFAULT_OLLAMA_URL),
            max_upload_bytes=int(
                os.environ.get("LOKAL_RAG_MAX_UPLOAD_BYTES", str(512 * 1024 * 1024))
            ),
            frontend_dir=(
                Path(os.environ["LOKAL_RAG_FRONTEND_DIST"]).expanduser()
                if os.environ.get("LOKAL_RAG_FRONTEND_DIST")
                else None
            ),
            allowed_hosts=tuple(
                host.strip().lower()
                for host in os.environ.get("LOKAL_RAG_ALLOWED_HOSTS", "").split(",")
                if host.strip()
            ),
        )

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir).expanduser().absolute()
        if self.frontend_dir is not None:
            self.frontend_dir = Path(self.frontend_dir).expanduser().absolute()
        self.allowed_hosts = tuple(
            host.strip().lower() for host in self.allowed_hosts if host.strip()
        )

    @property
    def database_path(self) -> Path:
        return self.data_dir / "rag.sqlite3"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def image_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.image_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
