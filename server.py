"""Kompatibilitäts-Einstiegspunkt; die Anwendung liegt in lokal_rag."""

from lokal_rag.server import create_server, main


def run_server():
    """Start the local API/server (legacy entry point)."""
    main([])


if __name__ == "__main__":
    main()
