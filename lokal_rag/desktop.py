from __future__ import annotations

import argparse
import logging
import threading
import time
import webbrowser
from pathlib import Path

from .config import AppConfig
from .server import create_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Lokales RAG Desktop")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--server-only", action="store_true", help="Kein Fenster öffnen")
    parser.add_argument("--browser", action="store_true", help="Statt pywebview den Browser verwenden")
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
    port = server.server_address[1]
    url = f"http://{config.host}:{port}/"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"Lokales RAG läuft unter {url}", flush=True)
    try:
        if args.server_only:
            while thread.is_alive():
                time.sleep(1)
        else:
            try:
                import webview
            except ImportError:
                if not args.browser:
                    print(
                        "pywebview ist nicht installiert; die Oberfläche wird im Browser geöffnet. "
                        "Für ein echtes Desktop-Fenster: pip install pywebview",
                        flush=True,
                    )
                webbrowser.open(url)
                while thread.is_alive():
                    time.sleep(1)
            else:
                try:
                    webview.create_window(
                        "Lokales RAG", url, width=1280, height=850,
                        min_size=(900, 600),
                    )
                    # The window owns the UI lifecycle; the API remains loopback-only.
                    webview.start()
                except Exception as exc:
                    print(
                        f"Desktop-Fenster konnte nicht gestartet werden: {exc}. "
                        "Die Oberfläche wird im Browser geöffnet.",
                        flush=True,
                    )
                    webbrowser.open(url)
                    while thread.is_alive():
                        time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        server.engine.db.close()


if __name__ == "__main__":
    main()
