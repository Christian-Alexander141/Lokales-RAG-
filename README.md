# Lokales RAG

Lokale RAG-Anwendung mit **React, TypeScript, Vite, Tailwind CSS und shadcn** im Frontend sowie einer Python-API im Backend. Die neue `index.html` ist nur der minimale Vite-Einstieg; die Anwendung liegt in `src/` und `components/`.

## Oberflächen und Projektstruktur

- **`/`** zeigt das ATLAS Business/Sales-Dashboard mit Beispiel-Daten, vier Ansichten, Dark Mode und lokalem CSV-Export.
- **`/?app=rag`** zeigt die bisherige Oberfläche für die lokale Dokumentenrecherche.
- Wiederverwendbare shadcn-Komponenten liegen unter **`components/ui/`**; die Dashboard-Komponente ist `components/ui/glassy-dashboard.tsx`, ihre scoped Styles liegen in `components/ui/glassy-dashboard-styles.ts`.
- Globale Tailwind-/shadcn-Styles liegen in **`src/index.css`**. Der Alias `@` zeigt auf das Projektroot, beispielsweise `@/components/ui` und `@/lib/utils`.

Die Dashboard-Daten sind Beispieldaten und bleiben im Browser. Das Hintergrundbild wird von der in der Komponente angegebenen Bildquelle geladen; Bildnachweis und eigene `backgroundImage`-/`backgroundCredit`-Props sind in `GlassyDashboardProps` vorgesehen.

Die empfohlene Runtime ist **Docker**. Ein Multi-Stage-Image baut das React-Frontend mit Node und startet danach Python mit dem gebauten Frontend und der API in einem Container. Dokumente, Index und Bildbeschreibungen bleiben bei lokaler Verwendung auf dem eigenen System. Eine ausdrücklich auf einen entfernten Server eingestellte Ollama-Adresse kann Dokumentkontext an diesen Server senden.

## Funktionen

- Fragen an lokale Dokumente mit Quellenangaben und optionalem Anwendungsfilter.
- Ollama-Modelle über die lokale API; lokal installierte Hugging-Face-Modelle aus dem Cache.
- Import einzelner Dateien oder Ordner sowie Datei-Upload.
- Asynchrone Importe mit Fortschrittsanzeige, Status und Abbruch.
- Inkrementelle Ordner-Synchronisation: standardmäßig manuell, Automatik nur pro Ordner per Opt-in. Gelöschte Dateien werden nicht aus dem Index entfernt.
- ZIP-Sicherungen mit SQLite-Datenbank, Bildcache, Uploads und Manifest; externe Originaldateien sind nicht enthalten.
- PDF, DOCX, ODT, TXT, Markdown, CSV, JSON, Log, Python, HTML und gängige Bildformate.
- Optionales OCR über Tesseract und optionale Bildbeschreibungen über ein Vision-Modell.
- SQLite/FTS5-Volltextsuche und optionale Vektorsuche über ein Embedding-Modell.
- Ohne ausgewähltes Chat-Modell funktioniert die Recherche als reine Textstellen-Suche.

Die Originaldateien werden bei der Indexierung nicht verändert.

## Docker-Schnellstart

Voraussetzung sind Docker und Docker Compose.

```bash
docker compose up --build
```

Danach ist die Anwendung unter **http://127.0.0.1:8765** erreichbar. Der Port ist standardmäßig absichtlich nur an Loopback gebunden.

### Dokumente und persistente Daten

- Lege eigene Dateien in `./documents/`. Der Ordner ist im Container read-only unter `/documents` gemountet.
- Für den Pfad-Import im Frontend beispielsweise `/documents` oder `/documents/handbuch.pdf` angeben. Pfade werden vom Python-Prozess im Container aufgelöst, nicht vom Browser.
- Der Index, Uploads, Bildcache und Sicherungen liegen im benannten Volume `lokal-rag-data` unter `/data`.
- `docker compose down` erhält das Volume. `docker compose down -v` löscht es und damit den lokalen Index.

### Ollama im Docker-Setup

Ollama wird auf dem Host installiert und gestartet, nicht im Anwendungscontainer:

```bash
ollama serve
ollama pull llama3.2
ollama pull llama3.2-vision
ollama pull nomic-embed-text
```

Compose setzt `OLLAMA_HOST` standardmäßig auf `http://host.docker.internal:11434` und ergänzt unter Linux den Host-Gateway. Ein abweichender Ollama-Server kann beim Start gesetzt werden:

```bash
OLLAMA_HOST=http://192.168.1.20:11434 docker compose up --build
```

Hugging Face ist im schlanken Standardimage nicht enthalten. Für diese optionale Provider-Variante müssen `requirements-huggingface.txt` in einem angepassten Image installiert und der lokale Modellcache gemountet werden. Die Anwendung lädt dabei weiterhin nur lokale Dateien (`local_files_only`).

### Zugriff aus dem LAN

Die Host-/Origin-Prüfung bleibt aktiv. Für einen bewussten Zugriff über einen anderen Hostnamen oder eine IP müssen beide freigegeben und der Port entsprechend veröffentlicht werden:

```yaml
# compose.yaml, nur bei Bedarf anpassen
ports:
  - "8765:8765"
environment:
  LOKAL_RAG_ALLOWED_HOSTS: rag.local
```

Alternativ kann `LOKAL_RAG_ALLOWED_HOSTS` als comma-getrennte Umgebungsvariable gesetzt werden. Das Öffnen für unvertraute Netzwerke wird nicht empfohlen.

## Lokale Entwicklung

### Backend und React-Devserver

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-backend.txt
npm ci
```

Terminal 1:

```bash
python -m lokal_rag.server --host 127.0.0.1 --port 8765
```

Terminal 2:

```bash
npm run dev
```

Vite läuft standardmäßig unter `http://127.0.0.1:5173` und proxied `/api` an den Python-Server. Das Dashboard ist unter `http://127.0.0.1:5173/` erreichbar, die RAG-Oberfläche unter `http://127.0.0.1:5173/?app=rag`. Die React-Entwicklung verwendet damit dieselben API-Routen wie Docker.

### Produktionsbuild ohne Docker

```bash
npm ci
npm run build
python -m lokal_rag.server --host 127.0.0.1 --port 8765
```

Python liefert dann `dist/index.html` und `dist/assets/*` aus. Ohne vorherigen Build antwortet `/` mit HTTP 503 und einem Hinweis auf `npm run build`.

Optional kann nach `python -m pip install -r requirements.txt` weiterhin `python app.py` für ein pywebview-Fenster verwendet werden. Auch hier muss das React-Frontend vorher gebaut sein. Docker ist der primäre Startweg.

## Bedienung

1. Unter **Modelle** Provider und Modelle einstellen und speichern.
2. Unter **Dokumente** einen Anwendungsnamen vergeben, einen Pfad eintragen oder Dateien auswählen und indexieren.
3. Unter **Fragen** eine Frage stellen und optional den Anwendungsbereich eingrenzen.
4. Die Antwort anhand der Quellen prüfen; Bildquellen werden direkt angezeigt.
5. Unter **Ordner & Backups** Ordner synchronisieren und ZIP-Sicherungen erstellen oder herunterladen.

Lokal liegt der Index standardmäßig unter `~/.local/share/lokal-rag/` (Linux) beziehungsweise `%APPDATA%\LokalesRAG\` (Windows). `LOKAL_RAG_DATA_DIR` oder `--data-dir` ändert den Ort. In Docker ist `/data` der Standardspeicherort.

## Lokale API

| Methode | Pfad | Zweck |
| --- | --- | --- |
| GET | `/api/health` | Status und Indexstatistik |
| GET | `/api/models?provider=ollama` | Installierte Modelle auflisten |
| GET | `/api/documents` | Dokumente, Anwendungen und Statistik |
| POST | `/api/documents/import` | Lokale Pfade synchron indexieren |
| POST | `/api/documents/upload` | Multipart-Dateien synchron indexieren |
| POST | `/api/jobs/import` | Importauftrag an die Warteschlange übergeben |
| POST | `/api/jobs/upload` | Upload als Hintergrundauftrag |
| GET | `/api/jobs` | Aufträge mit Status und Fortschritt |
| GET | `/api/jobs/{id}` | Einzelnen Auftrag abfragen |
| POST | `/api/jobs/{id}/cancel` | Auftrag abbrechen |
| GET | `/api/sync/status` | Status der Ordner-Synchronisation |
| POST | `/api/sync/folders` | Ordner registrieren (`auto: true` für Automatik) |
| POST | `/api/sync/folders/remove` | Ordner entfernen, Indexeinträge bleiben |
| POST | `/api/sync/scan` | Manueller Scan |
| GET | `/api/backups` | Sicherungen auflisten |
| POST | `/api/backups` | ZIP-Sicherung erstellen |
| GET | `/api/backups/{name}` | Sicherung herunterladen |
| POST | `/api/ask` | Frage mit Quellen beantworten |
| DELETE | `/api/documents/{id}` | Dokument aus dem Index entfernen |
| GET | `/api/images/{id}` | Extrahiertes Bild anzeigen |
| GET | `/api/documents/{id}/file` | Originaldatei ausliefern |

## Optionale Desktop-Paketbuilds

Die bestehenden PyInstaller-/Flatpak-/Snap-Skripte wurden auf das React-`dist` umgestellt und führen den Frontend-Build vor dem Paketbuild aus:

```bash
bash packaging/build-linux.sh
bash packaging/build-flatpak.sh
bash packaging/build-snap.sh
```

Unter Windows wird `packaging\build-windows.bat` verwendet. Diese Paketartefakte sind optional und wurden im Zuge der Docker-Umstellung nicht neu gebaut oder auf sauberen Zielsystemen getestet.

## Tests und Prüfungen

```bash
npm run typecheck
npm run build
python -m unittest discover -s tests -v
python -m compileall -q lokal_rag app.py server.py
docker compose config
docker build -t lokales-rag .
```

Die Python-Tests verwenden temporäre Verzeichnisse und benötigen weder Ollama noch ein Sprachmodell.
