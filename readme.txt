Lokales RAG – React + Docker
===========================

Start:  docker compose up --build
URL:    http://127.0.0.1:8765
Doku:   README.md

Dashboard: /          (ATLAS Business/Sales)
RAG-UI:    /?app=rag  (lokale Dokumentenrecherche)

Frontend: React, TypeScript, Vite, Tailwind CSS und shadcn.
UI-Komponenten: components/ui
Globale Styles: src/index.css
Backend: Python-API mit SQLite/FTS5, Ollama und optionalem Hugging Face.

Eigene Dokumente liegen in ./documents und sind im Container unter
/documents read-only verfügbar. Index und Uploads liegen im Volume
lokal-rag-data unter /data.

Tests: python -m unittest discover -s tests -v
Frontend-Prüfung: npm run typecheck && npm run build
