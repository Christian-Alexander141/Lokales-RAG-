import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  defaultSettings,
  errorMessage,
  formatBytes,
  readLocalSettings,
  terminalJobStates,
} from "./api.js";
import {
  Button,
  Card,
  Field,
  Heading,
  Icon,
  SelectChevron,
  StatusMessage,
  cx,
} from "./ui.jsx";

const sectionTitles = {
  ask: "Fragen an deine Dokumente",
  documents: "Dein lokaler Dokumentenindex",
  models: "Modelle und Verbindungen",
  sync: "Ordner-Synchronisation und Sicherungen",
};

const navigation = [
  { id: "ask", label: "Fragen", icon: "message" },
  { id: "documents", label: "Dokumente", icon: "file" },
  { id: "models", label: "Modelle", icon: "settings" },
  { id: "sync", label: "Ordner & Backups", icon: "sync" },
];

const emptyStats = { documents: 0, chunks: 0, images: 0 };

function resultMessage(results = []) {
  const succeeded = results.filter((result) => result.ok);
  const failed = results.filter((result) => !result.ok);
  const warnings = [...new Set(results.flatMap((result) => result.warnings || []))];
  const lines = [`${succeeded.length} Datei(en) indexiert, ${failed.length} fehlgeschlagen.`];
  failed.forEach((result) => lines.push(`${result.name || "Datei"}: ${result.error || "Unbekannter Fehler"}`));
  lines.push(...warnings);
  return {
    text: lines.join("\n"),
    failed: failed.length > 0,
    succeeded: succeeded.length,
    failedCount: failed.length,
  };
}

export default function App() {
  const [section, setSection] = useState("ask");
  const [settings, setSettings] = useState(readLocalSettings);
  const [documents, setDocuments] = useState([]);
  const [applications, setApplications] = useState([]);
  const [stats, setStats] = useState(emptyStats);
  const [connected, setConnected] = useState(null);
  const [toast, setToast] = useState(null);
  const [pending, setPending] = useState(null);

  const [question, setQuestion] = useState("");
  const [askApplication, setAskApplication] = useState("");
  const [topK, setTopK] = useState(6);
  const [askLoading, setAskLoading] = useState(false);
  const [answer, setAnswer] = useState(null);
  const [askError, setAskError] = useState("");

  const [application, setApplication] = useState("");
  const [paths, setPaths] = useState("");
  const [files, setFiles] = useState([]);
  const [describeImages, setDescribeImages] = useState(true);
  const [useOcr, setUseOcr] = useState(true);
  const [importMessage, setImportMessage] = useState("");
  const [importIsError, setImportIsError] = useState(false);
  const [activeJob, setActiveJob] = useState(null);
  const [activeJobId, setActiveJobId] = useState(null);
  const fileInputRef = useRef(null);

  const [models, setModels] = useState([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelMessage, setModelMessage] = useState("");
  const [modelIsError, setModelIsError] = useState(false);

  const [syncStatus, setSyncStatus] = useState(null);
  const [syncPath, setSyncPath] = useState("");
  const [syncApplication, setSyncApplication] = useState("");
  const [syncAuto, setSyncAuto] = useState(false);
  const [syncPolling, setSyncPolling] = useState(false);
  const [backups, setBackups] = useState([]);

  const notify = useCallback((message, error = false) => {
    setToast({ message, error });
  }, []);

  const refreshDocuments = useCallback(async () => {
    try {
      const data = await api("/api/documents");
      setDocuments(data.documents || []);
      setApplications(data.applications || []);
      setStats(data.stats || emptyStats);
      setConnected(true);
      return data;
    } catch (error) {
      setConnected(false);
      throw error;
    }
  }, []);

  const refreshSync = useCallback(async () => {
    const data = await api("/api/sync/status");
    setSyncStatus(data.status);
    return data.status;
  }, []);

  const refreshBackups = useCallback(async () => {
    const data = await api("/api/backups");
    setBackups(data.backups || []);
    return data.backups;
  }, []);

  const resumeActiveJob = useCallback(async () => {
    const data = await api("/api/jobs");
    const active = (data.jobs || []).find((job) => !terminalJobStates.has(job.status));
    if (active) {
      setActiveJob(active);
      setActiveJobId(active.id);
    }
  }, []);

  const refreshModels = useCallback(async (settingsToUse = settings) => {
    setModelsLoading(true);
    setModelIsError(false);
    setModelMessage("Verbindung zum Provider wird geprüft …");
    const query = new URLSearchParams({ provider: settingsToUse.provider });
    if (settingsToUse.ollama_url) query.set("ollama_url", settingsToUse.ollama_url);
    if (settingsToUse.hf_home) query.set("hf_home", settingsToUse.hf_home);
    try {
      const data = await api(`/api/models?${query.toString()}`);
      setModels(data.models || []);
      setModelMessage(`${(data.models || []).length} installierte Modelle gefunden.`);
    } catch (error) {
      setModels([]);
      setModelMessage(errorMessage(error));
      setModelIsError(true);
    } finally {
      setModelsLoading(false);
    }
  }, [settings]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(() => setToast(null), 5200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    const localSettings = readLocalSettings();
    setSettings(localSettings);
    void refreshDocuments().catch((error) => notify(errorMessage(error), true));
    void resumeActiveJob().catch(() => undefined);
    void api("/api/settings")
      .then((data) => {
        let hasLocalSettings = false;
        try {
          hasLocalSettings = Boolean(localStorage.getItem("lokal-rag-settings"));
        } catch {
          hasLocalSettings = false;
        }
        if (!hasLocalSettings) setSettings({ ...defaultSettings, ...data.settings });
      })
      .catch(() => undefined);
    void refreshModels(localSettings);
  }, []);

  useEffect(() => {
    if (!activeJobId) return undefined;
    let cancelled = false;
    let timer;

    const poll = async () => {
      try {
        const data = await api(`/api/jobs/${activeJobId}`);
        if (cancelled) return;
        const job = data.job;
        setActiveJob(job);
        if (!terminalJobStates.has(job.status)) {
          timer = window.setTimeout(poll, 700);
          return;
        }
        setActiveJobId(null);
        if (job.status === "completed") {
          const result = resultMessage(job.results);
          setImportMessage(result.text);
          setImportIsError(result.failed);
          notify(
            result.failed
              ? `${result.failedCount} Datei(en) konnten nicht indexiert werden.`
              : `${result.succeeded} Datei(en) erfolgreich indexiert.`,
            result.failed,
          );
          void refreshDocuments().catch((error) => notify(errorMessage(error), true));
        } else if (job.status === "cancelled") {
          setImportMessage("Import abgebrochen. Bereits verarbeitete Dateien bleiben im Index.");
          setImportIsError(false);
          void refreshDocuments().catch(() => undefined);
        } else {
          const message = job.error || job.message || "Import fehlgeschlagen.";
          setImportMessage(message);
          setImportIsError(true);
          notify(message, true);
        }
      } catch (error) {
        if (cancelled) return;
        setActiveJobId(null);
        setImportMessage(errorMessage(error));
        setImportIsError(true);
      }
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [activeJobId, notify, refreshDocuments]);

  useEffect(() => {
    if (!syncPolling) return undefined;
    let cancelled = false;
    let timer;
    const poll = async () => {
      try {
        const status = await refreshSync();
        if (cancelled) return;
        if (status.scanning) {
          timer = window.setTimeout(poll, 800);
        } else {
          setSyncPolling(false);
          void refreshDocuments().catch(() => undefined);
          void resumeActiveJob().catch(() => undefined);
        }
      } catch (error) {
        if (!cancelled) {
          setSyncPolling(false);
          notify(errorMessage(error), true);
        }
      }
    };
    timer = window.setTimeout(poll, 500);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [syncPolling, refreshSync, refreshDocuments, resumeActiveJob, notify]);

  useEffect(() => {
    if (section !== "sync") return;
    void refreshSync().catch(() => undefined);
    void refreshBackups().catch(() => undefined);
  }, [section, refreshSync, refreshBackups]);

  function updateSetting(key, value) {
    setSettings((current) => ({ ...current, [key]: value }));
  }

  function importOptions(applicationName = application) {
    return {
      application: applicationName.trim(),
      describe_images: describeImages,
      use_ocr: useOcr,
      ...settings,
    };
  }

  async function saveSettings() {
    setPending("save-settings");
    let savedLocally = true;
    try {
      localStorage.setItem("lokal-rag-settings", JSON.stringify(settings));
    } catch {
      savedLocally = false;
    }
    try {
      await api("/api/settings", { method: "POST", body: JSON.stringify(settings) });
      notify(savedLocally ? "Modellauswahl lokal gespeichert." : "Einstellungen auf dem Server gespeichert; Browser-Speicher ist nicht verfügbar.", !savedLocally);
    } catch (error) {
      notify(`Server-Einstellungen nicht gespeichert: ${errorMessage(error)}`, true);
    } finally {
      setPending(null);
    }
  }

  async function askQuestion(event) {
    event.preventDefault();
    if (!question.trim()) {
      notify("Bitte eine Frage eingeben.", true);
      return;
    }
    setAskLoading(true);
    setAskError("");
    setAnswer(null);
    try {
      const data = await api("/api/ask", {
        method: "POST",
        body: JSON.stringify({
          question: question.trim(),
          application: askApplication,
          top_k: Math.min(20, Math.max(1, Number(topK) || 6)),
          ...settings,
        }),
      });
      setAnswer(data);
    } catch (error) {
      setAskError(errorMessage(error));
      notify(errorMessage(error), true);
    } finally {
      setAskLoading(false);
    }
  }

  async function submitImport(event) {
    event.preventDefault();
    const selectedPaths = paths.split("\n").map((value) => value.trim()).filter(Boolean);
    if (!selectedPaths.length) {
      notify("Bitte mindestens einen Pfad eingeben.", true);
      return;
    }
    setPending("import-paths");
    setImportIsError(false);
    setImportMessage("Importauftrag wird an die Warteschlange übergeben …");
    try {
      const data = await api("/api/jobs/import", {
        method: "POST",
        body: JSON.stringify({ paths: selectedPaths, ...importOptions() }),
      });
      setActiveJob(data.job);
      setActiveJobId(data.job.id);
      setImportMessage("");
    } catch (error) {
      setImportMessage(errorMessage(error));
      setImportIsError(true);
      notify(errorMessage(error), true);
    } finally {
      setPending(null);
    }
  }

  async function uploadFiles() {
    if (!files.length) {
      notify("Bitte zuerst Dateien auswählen.", true);
      return;
    }
    setPending("upload-files");
    setImportIsError(false);
    setImportMessage("Upload läuft, danach startet die Indexierung …");
    const body = new FormData();
    files.forEach((file) => body.append("files", file, file.name));
    Object.entries(importOptions()).forEach(([key, value]) => body.append(key, String(value)));
    try {
      const data = await api("/api/jobs/upload", { method: "POST", body });
      setActiveJob(data.job);
      setActiveJobId(data.job.id);
      setFiles([]);
      if (fileInputRef.current) fileInputRef.current.value = "";
      setImportMessage("");
    } catch (error) {
      setImportMessage(errorMessage(error));
      setImportIsError(true);
      notify(errorMessage(error), true);
    } finally {
      setPending(null);
    }
  }

  async function cancelActiveJob() {
    if (!activeJobId) return;
    try {
      await api(`/api/jobs/${activeJobId}/cancel`, { method: "POST" });
      notify("Abbruch angefordert. Der aktuelle Verarbeitungsschritt wird noch beendet.");
    } catch (error) {
      notify(errorMessage(error), true);
    }
  }

  async function deleteDocument(document) {
    if (!window.confirm(`"${document.name}" aus dem lokalen Index entfernen? Die Originaldatei bleibt erhalten.`)) return;
    try {
      await api(`/api/documents/${document.id}`, { method: "DELETE" });
      await refreshDocuments();
      notify("Dokument aus dem Index entfernt. Die Originaldatei wurde nicht gelöscht.");
    } catch (error) {
      notify(errorMessage(error), true);
    }
  }

  async function addSyncFolder(event) {
    event.preventDefault();
    if (!syncPath.trim()) {
      notify("Bitte einen Ordnerpfad eingeben.", true);
      return;
    }
    setPending("sync-add");
    try {
      const data = await api("/api/sync/folders", {
        method: "POST",
        body: JSON.stringify({
          path: syncPath.trim(),
          auto: syncAuto,
          ...importOptions(syncApplication),
        }),
      });
      setSyncStatus(data.status);
      setSyncPath("");
      notify("Ordner registriert. Starte den ersten Scan über „Jetzt synchronisieren“.");
    } catch (error) {
      notify(errorMessage(error), true);
    } finally {
      setPending(null);
    }
  }

  async function removeSyncFolder(path) {
    if (!window.confirm(`Ordner "${path}" aus der Synchronisation entfernen? Indexierte Dokumente bleiben erhalten.`)) return;
    try {
      const data = await api("/api/sync/folders/remove", {
        method: "POST",
        body: JSON.stringify({ path }),
      });
      setSyncStatus(data.status);
      notify("Ordner entfernt. Vorhandene Indexeinträge wurden nicht gelöscht.");
    } catch (error) {
      notify(errorMessage(error), true);
    }
  }

  async function scanFolders(path) {
    setPending(path ? `scan-${path}` : "scan-all");
    try {
      const data = await api("/api/sync/scan", {
        method: "POST",
        body: JSON.stringify(path ? { path } : {}),
      });
      setSyncStatus(data.status);
      setSyncPolling(true);
    } catch (error) {
      notify(errorMessage(error), true);
    } finally {
      setPending(null);
    }
  }

  async function createBackup() {
    setPending("backup-create");
    try {
      const data = await api("/api/backups", { method: "POST" });
      notify(`Sicherung ${data.backup.name} erstellt.`);
      await refreshBackups();
    } catch (error) {
      notify(errorMessage(error), true);
    } finally {
      setPending(null);
    }
  }

  const jobProgress = Math.max(0, Math.min(100, Number(activeJob?.progress || 0)));
  const jobIsTerminal = activeJob ? terminalJobStates.has(activeJob.status) : true;
  const answerMode = answer
    ? ({ generated: "Modellantwort", retrieval_only: "Nur Textstellen", no_context: "Keine Treffer" })[answer.mode] || answer.mode
    : "Bereit";
  const folders = syncStatus?.folders || [];
  const syncMessages = syncStatus
    ? [
        syncStatus.automatic_enabled ? `Automatik aktiv (Intervall ${syncStatus.interval_seconds} s).` : "Automatik ist aus – Scans laufen nur manuell.",
        syncStatus.scanning ? "Scan läuft …" : "",
        syncStatus.last_scan ? `Letzter Scan: ${new Date(syncStatus.last_scan).toLocaleString()}` : "",
        syncStatus.last_submitted ? `${syncStatus.last_submitted} Datei(en) zuletzt zur Indexierung übergeben.` : "",
        syncStatus.last_error ? `Fehler: ${syncStatus.last_error}` : "",
      ].filter(Boolean)
    : [];

  return (
    <div className="app-shell">
      <div className="app-layout">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-mark">LR</div>
            <div>
              <p className="brand-name">Lokales RAG</p>
              <p className="brand-subtitle">Dein Wissen. Dein Rechner.</p>
            </div>
          </div>
          <nav className="side-nav" aria-label="Hauptnavigation">
            {navigation.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                aria-current={section === item.id ? "page" : undefined}
                className={cx("nav-item", section === item.id && "nav-item-active")}
              >
                <Icon name={item.icon} size={17} />
                {item.label}
              </button>
            ))}
          </nav>
          <div className="sidebar-footer">
            <p>Alle Dokumente und Antworten bleiben lokal.</p>
            <div className="connection-status">
              <span className={cx("status-dot", connected === true ? "status-online" : connected === false ? "status-offline" : "status-pending")} />
              <span>{connected === true ? "Lokaler Dienst verbunden" : connected === false ? "Lokaler Dienst nicht erreichbar" : "Verbindung wird geprüft"}</span>
            </div>
          </div>
        </aside>

        <div className="workspace">
          <header className="topbar">
            <div className="topbar-inner">
              <div>
                <p className="eyebrow">Lokaler Arbeitsbereich</p>
                <h1>{sectionTitles[section]}</h1>
              </div>
              <div className="stats" aria-label="Indexstatistik">
                {[
                  { label: "Dokumente", value: stats.documents },
                  { label: "Textstellen", value: stats.chunks },
                  { label: "Bilder", value: stats.images },
                ].map((item) => (
                  <div key={item.label} className="stat-card">
                    <strong>{item.value}</strong>
                    <span>{item.label}</span>
                  </div>
                ))}
              </div>
            </div>
            <nav className="mobile-nav" aria-label="Mobile Navigation">
              {navigation.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSection(item.id)}
                  aria-current={section === item.id ? "page" : undefined}
                  className={cx("mobile-nav-item", section === item.id && "nav-item-active")}
                >
                  {item.label}
                </button>
              ))}
            </nav>
          </header>

          <main className="content">
            {section === "ask" && (
              <>
                <div className="grid grid-2 ask-grid">
                  <Card>
                    <Heading step="01" title="Was möchtest du wissen?" description="Stelle eine konkrete Frage an deinen lokalen Dokumentenbestand." />
                    <form onSubmit={askQuestion}>
                      <Field label="Deine Frage" htmlFor="question">
                        <textarea
                          id="question"
                          className="input textarea question-input"
                          value={question}
                          onChange={(event) => setQuestion(event.target.value)}
                          onKeyDown={(event) => {
                            if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
                              event.currentTarget.form?.requestSubmit();
                            }
                          }}
                          rows={6}
                          placeholder="Zum Beispiel: Welche Anforderungen gelten für die Anwendung Skima bei der Prüfung von Zeichnungen?"
                        />
                      </Field>
                      <div className="form-row ask-options">
                        <Field label="Anwendungsbereich" htmlFor="ask-application">
                          <div className="select-wrap">
                            <select id="ask-application" className="input select" value={askApplication} onChange={(event) => setAskApplication(event.target.value)}>
                              <option value="">Alle Anwendungen</option>
                              {applications.map((item) => <option key={item.application} value={item.application}>{item.application} ({item.document_count})</option>)}
                            </select>
                            <SelectChevron />
                          </div>
                        </Field>
                        <Field label="Anzahl Quellen" htmlFor="top-k" className="top-k-field">
                          <input id="top-k" className="input" type="number" min={1} max={20} value={topK} onChange={(event) => setTopK(Number(event.target.value))} />
                        </Field>
                      </div>
                      <Button type="submit" disabled={askLoading} className="full-width submit-button">
                        <Icon name={askLoading ? "refresh" : "search"} className={askLoading ? "spin" : ""} />
                        {askLoading ? "Quellen werden durchsucht …" : "Antwort erzeugen"}
                      </Button>
                    </form>
                    <p className="help-text">Ohne ausgewähltes Modell erhältst du die relevantesten Textstellen direkt. Mit Modell wird die Antwort auf diese Quellen gestützt.</p>
                  </Card>

                  <Card>
                    <div className="card-title-row">
                      <h2>Antwort</h2>
                      <span className={cx("badge", answer?.mode === "generated" ? "badge-primary" : "badge-muted")}>
                        {askLoading ? "Arbeitet" : askError ? "Fehler" : answerMode}
                      </span>
                    </div>
                    <div className="answer-box" aria-live="polite">
                      {askLoading ? "Der lokale Index wird durchsucht und die Antwort wird erstellt …" : askError || answer?.answer || "Die Antwort und ihre Quellen erscheinen hier."}
                    </div>
                    {!!answer?.warnings?.length && (
                      <div className="warnings">
                        {answer.warnings.map((warning, index) => <p key={`${warning}-${index}`} className="warning-item">{warning}</p>)}
                      </div>
                    )}
                  </Card>
                </div>

                <Card className="sources-card">
                  <div className="card-title-row">
                    <div>
                      <h2>Quellen</h2>
                      <p className="card-description">Jede Fundstelle verweist auf Dokument, Seite oder Bild.</p>
                    </div>
                    <span className="muted-small">{answer?.sources?.length ? `${answer.sources.length} Fundstellen` : ""}</span>
                  </div>
                  {!answer?.sources?.length ? (
                    <p className="empty-state">Noch keine Suche ausgeführt.</p>
                  ) : (
                    <div className="source-list">
                      {answer.sources.map((source) => (
                        <article key={`${source.document_id}-${source.number}`} className="source-item">
                          <div className="source-header">
                            <div>
                              <h3><span className="source-number">[{source.number}]</span>{source.document || "Dokument"}</h3>
                              <p className="metadata">{source.source || "Textstelle"}{source.application ? ` · ${source.application}` : ""} · {source.kind || "Text"}</p>
                            </div>
                            <a href={`/api/documents/${source.document_id}/file`} target="_blank" rel="noopener" className="text-link">Original öffnen</a>
                          </div>
                          <p className="source-excerpt">{source.excerpt}</p>
                          {source.image_id && <img src={`/api/images/${source.image_id}`} alt={`Bildquelle aus ${source.document || "Dokument"}`} loading="lazy" className="source-image" />}
                        </article>
                      ))}
                    </div>
                  )}
                </Card>
              </>
            )}

            {section === "documents" && (
              <div className="grid documents-grid">
                <Card>
                  <Heading step="02" title="Dokumente indexieren" description="Originaldateien bleiben unverändert. Der Index liegt lokal in deinem Benutzerverzeichnis." />
                  <form onSubmit={submitImport}>
                    <Field label="Anwendung oder Projekt" htmlFor="application">
                      <input id="application" className="input" list="application-list" value={application} onChange={(event) => setApplication(event.target.value)} placeholder="z. B. Skima, CAD, Genehmigungen" />
                      <datalist id="application-list">{applications.map((item) => <option key={item.application} value={item.application} />)}</datalist>
                    </Field>
                    <Field label="Lokaler Dateipfad oder Ordner" htmlFor="paths" className="field-spaced">
                      <textarea id="paths" className="input textarea" value={paths} onChange={(event) => setPaths(event.target.value)} rows={3} placeholder={"C:\\Dokumente\\Projekt\n/home/alex/Dokumente/Projekt"} />
                    </Field>
                    <Button type="submit" variant="secondary" disabled={pending === "import-paths"} className="full-width button-spaced">
                      <Icon name="folder" />{pending === "import-paths" ? "Import wird gestartet …" : "Pfad indexieren"}
                    </Button>
                  </form>
                  <div className="divider"><span />oder Dateien auswählen<span /></div>
                  <label className="file-drop">
                    <Icon name="upload" size={22} className="file-drop-icon" />
                    <strong>Dateien hier auswählen</strong>
                    <span>PDF, DOCX, ODT, TXT, MD und Bilder</span>
                    <input
                      ref={fileInputRef}
                      type="file"
                      multiple
                      className="visually-hidden"
                      accept=".pdf,.docx,.odt,.txt,.md,.markdown,.csv,.json,.log,.py,.html,.htm,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff"
                      onChange={(event) => setFiles(Array.from(event.target.files || []))}
                    />
                  </label>
                  {!!files.length && <div className="file-list">{files.map((file, index) => <p key={`${file.name}-${file.size}-${index}`}>{file.name} · {formatBytes(file.size)}</p>)}</div>}
                  <Button variant="secondary" onClick={() => void uploadFiles()} disabled={pending === "upload-files"} className="full-width button-spaced">
                    <Icon name="upload" />{pending === "upload-files" ? "Dateien werden hochgeladen …" : "Dateien hochladen und indexieren"}
                  </Button>
                  <div className="check-group">
                    <label className="check-row"><input type="checkbox" checked={describeImages} onChange={(event) => setDescribeImages(event.target.checked)} />Bilder mit Vision-Modell beschreiben</label>
                    <label className="check-row"><input type="checkbox" checked={useOcr} onChange={(event) => setUseOcr(event.target.checked)} />Text in Bildern per OCR erkennen</label>
                  </div>
                  {activeJob && (
                    <div className="job-progress">
                      <div className="progress-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={jobProgress}>
                        <div className="progress-bar" style={{ width: `${jobProgress}%` }} />
                      </div>
                      <div className="progress-label">
                        <span>{activeJob.message} ({jobProgress.toFixed(0)} %)</span>
                        <Button variant="ghost" size="sm" disabled={jobIsTerminal || !activeJobId} onClick={() => void cancelActiveJob()} className="danger-text">Abbrechen</Button>
                      </div>
                    </div>
                  )}
                  <StatusMessage error={importIsError}>{importMessage}</StatusMessage>
                </Card>

                <Card>
                  <div className="card-title-row align-start">
                    <div>
                      <h2>Lokaler Index</h2>
                      <p className="card-description">Nach Anwendung filterbare Dokumente und Bilder.</p>
                    </div>
                    <Button variant="secondary" size="sm" onClick={() => void refreshDocuments().catch((error) => notify(errorMessage(error), true))}>
                      <Icon name="refresh" size={15} />Aktualisieren
                    </Button>
                  </div>
                  {!documents.length ? <p className="empty-state tall">Noch keine Dokumente indexiert.</p> : (
                    <div className="document-list">
                      {documents.map((document) => (
                        <article key={document.id} className="document-item">
                          <h3>{document.name}</h3>
                          <p className="metadata">{document.application || "Ohne Anwendungsbereich"} · {document.chunk_count} Textstellen · {document.image_count} Bilder</p>
                          <p className="path-text">{document.path}</p>
                          <div className="document-actions">
                            <a href={`/api/documents/${document.id}/file`} target="_blank" rel="noopener" className="text-link">Original öffnen</a>
                            <Button variant="ghost" size="sm" onClick={() => void deleteDocument(document)} className="danger-text push-right"><Icon name="trash" size={15} />Aus Index entfernen</Button>
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </Card>
              </div>
            )}

            {section === "models" && (
              <Card className="models-card">
                <Heading step="03" title="Lokale Sprachmodelle" description="Wähle installierte Modelle von Ollama oder aus deinem Hugging-Face-Cache. Es werden keine Modelle in eine Cloud hochgeladen." />
                <div className="form-grid">
                  <Field label="Provider" htmlFor="provider">
                    <div className="select-wrap">
                      <select id="provider" className="input select" value={settings.provider} onChange={(event) => updateSetting("provider", event.target.value)}>
                        <option value="ollama">Ollama (lokal)</option>
                        <option value="huggingface">Hugging Face (lokal)</option>
                      </select>
                      <SelectChevron />
                    </div>
                  </Field>
                  <Field label="Ollama-Adresse" htmlFor="ollama-url"><input id="ollama-url" className="input" value={settings.ollama_url} onChange={(event) => updateSetting("ollama_url", event.target.value)} /></Field>
                  <Field label="Chat-Modell" htmlFor="model">
                    <input id="model" className="input" list="model-list" value={settings.model} onChange={(event) => updateSetting("model", event.target.value)} placeholder="Modellname oder lokale Modell-ID" />
                    <datalist id="model-list">{models.filter((model) => model.local !== false).map((model) => <option key={model.id} value={model.id}>{model.name}</option>)}</datalist>
                  </Field>
                  <Field label="Vision-Modell (optional)" htmlFor="vision-model">
                    <input id="vision-model" className="input" list="vision-model-list" value={settings.vision_model} onChange={(event) => updateSetting("vision_model", event.target.value)} placeholder="z. B. llama3.2-vision" />
                    <datalist id="vision-model-list">{models.filter((model) => model.vision || settings.provider === "huggingface").map((model) => <option key={model.id} value={model.id}>{model.name}</option>)}</datalist>
                  </Field>
                  <Field label="Embedding-Modell (optional)" htmlFor="embedding-model">
                    <input id="embedding-model" className="input" list="embedding-model-list" value={settings.embedding_model} onChange={(event) => updateSetting("embedding_model", event.target.value)} placeholder="Für zusätzliche Vektorsuche" />
                    <datalist id="embedding-model-list">{models.filter((model) => model.local !== false).map((model) => <option key={model.id} value={model.id}>{model.name}</option>)}</datalist>
                  </Field>
                  <Field label="Hugging-Face-Cache (optional)" htmlFor="hf-home"><input id="hf-home" className="input" value={settings.hf_home} onChange={(event) => updateSetting("hf_home", event.target.value)} placeholder="z. B. /home/alex/.cache/huggingface" /></Field>
                </div>
                <div className="button-row">
                  <Button variant="secondary" onClick={() => void refreshModels()} disabled={modelsLoading}><Icon name="refresh" className={modelsLoading ? "spin" : ""} />Modelle laden</Button>
                  <Button onClick={() => void saveSettings()} disabled={pending === "save-settings"}><Icon name="save" />Einstellungen speichern</Button>
                </div>
                <StatusMessage error={modelIsError}>{modelMessage}</StatusMessage>
                <div className="models-list-section">
                  <h3>Gefundene Modelle</h3>
                  {!models.length ? <p className="empty-state">Keine Modelle gefunden. Prüfe die Provider-Adresse oder den lokalen Cache.</p> : (
                    <div className="model-list">
                      {models.map((model) => (
                        <div key={model.id} className="model-item">
                          <div>
                            <p className="model-name">{model.name}</p>
                            <p className="metadata">{[model.family, formatBytes(model.size), model.vision ? "Vision" : "Text", model.local === false ? "Cloud (deaktiviert)" : "lokal"].filter(Boolean).join(" · ")}</p>
                          </div>
                          <Button variant="secondary" size="sm" disabled={model.local === false} onClick={() => { updateSetting("model", model.id); notify(`${model.id} als Chat-Modell ausgewählt.`); }}>
                            {model.local === false ? "Nicht lokal" : "Als Chat-Modell"}
                          </Button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
                <p className="help-text models-help">Hugging Face lädt ausschließlich lokale Dateien (<code>local_files_only</code>). Für diese Provider-Variante werden <code>transformers</code> und <code>torch</code> benötigt. OCR benötigt zusätzlich Tesseract.</p>
              </Card>
            )}

            {section === "sync" && (
              <>
                <div className="grid grid-2">
                  <Card>
                    <Heading step="04" title="Ordner-Synchronisation" description="Ordner bleiben standardmäßig manuell. Nur Ordner mit aktivierter Automatik werden regelmäßig geprüft. Gelöschte Dateien werden nie aus dem Index entfernt." />
                    <form onSubmit={addSyncFolder}>
                      <Field label="Ordnerpfad" htmlFor="sync-path"><input id="sync-path" className="input" value={syncPath} onChange={(event) => setSyncPath(event.target.value)} placeholder="/documents/Projekt" /></Field>
                      <Field label="Anwendung oder Projekt" htmlFor="sync-application" className="field-spaced"><input id="sync-application" className="input" list="application-list" value={syncApplication} onChange={(event) => setSyncApplication(event.target.value)} placeholder="z. B. Skima" /></Field>
                      <label className="check-row check-spaced"><input type="checkbox" checked={syncAuto} onChange={(event) => setSyncAuto(event.target.checked)} />Ordner automatisch regelmäßig synchronisieren</label>
                      <Button type="submit" variant="secondary" disabled={pending === "sync-add"} className="full-width button-spaced"><Icon name="plus" />Ordner hinzufügen</Button>
                    </form>
                    <Button variant="secondary" onClick={() => void scanFolders()} disabled={pending === "scan-all"} className="full-width button-small-spaced"><Icon name="sync" />Alle Ordner jetzt synchronisieren</Button>
                    <StatusMessage error={Boolean(syncStatus?.last_error)}>{syncMessages.join("\n")}</StatusMessage>
                  </Card>
                  <Card>
                    <div className="card-title-row align-start">
                      <div><h2>Überwachte Ordner</h2><p className="card-description">Inkrementell: Nur neue oder geänderte Dateien werden indexiert.</p></div>
                      <Button variant="secondary" size="sm" onClick={() => void refreshSync().catch((error) => notify(errorMessage(error), true))}><Icon name="refresh" size={15} />Aktualisieren</Button>
                    </div>
                    {!folders.length ? <p className="empty-state tall">Noch keine Ordner registriert.</p> : (
                      <div className="folder-list">
                        {folders.map((folder) => (
                          <article key={folder.path} className="folder-item">
                            <h3>{folder.path}</h3>
                            <p className="metadata">{folder.application || "Ohne Anwendungsbereich"} · {folder.auto ? "automatisch" : "manuell"}</p>
                            <div className="button-row">
                              <Button variant="secondary" size="sm" onClick={() => void scanFolders(folder.path)}>Jetzt synchronisieren</Button>
                              <Button variant="ghost" size="sm" onClick={() => void removeSyncFolder(folder.path)} className="danger-text">Entfernen</Button>
                            </div>
                          </article>
                        ))}
                      </div>
                    )}
                  </Card>
                </div>
                <Card className="backup-card">
                  <div className="card-title-row align-start backup-header">
                    <div><h2>Lokale Sicherungen</h2><p className="card-description">ZIP mit Index-Datenbank, Bildcache und Uploads. Externe Originaldateien sind nicht enthalten.</p></div>
                    <Button onClick={() => void createBackup()} disabled={pending === "backup-create"}><Icon name="database" />{pending === "backup-create" ? "Sicherung wird erstellt …" : "Neue Sicherung erstellen"}</Button>
                  </div>
                  {!backups.length ? <p className="empty-state">Noch keine Sicherungen erstellt.</p> : (
                    <div className="backup-list">
                      {backups.map((backup) => (
                        <article key={backup.name} className="backup-item">
                          <div><h3>{backup.name}</h3><p className="metadata">{formatBytes(backup.size)}{backup.created_at ? ` · ${new Date(backup.created_at).toLocaleString()}` : ""}</p></div>
                          <a href={`/api/backups/${encodeURIComponent(backup.name)}`} className="text-link">ZIP herunterladen</a>
                        </article>
                      ))}
                    </div>
                  )}
                </Card>
              </>
            )}
          </main>
        </div>
      </div>

      {toast && (
        <div role="status" className={cx("toast", toast.error ? "toast-error" : "toast-success")}>
          <Icon name={toast.error ? "x" : "check"} size={20} className="toast-icon" />
          <span>{toast.message}</span>
          <button type="button" onClick={() => setToast(null)} aria-label="Benachrichtigung schließen" className="toast-close"><Icon name="x" size={16} /></button>
        </div>
      )}
    </div>
  );
}
