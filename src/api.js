export const defaultSettings = {
  provider: "ollama",
  model: "",
  vision_model: "",
  embedding_model: "",
  ollama_url: "http://127.0.0.1:11434",
  hf_home: "",
};

export const terminalJobStates = new Set(["completed", "failed", "cancelled"]);

export function errorMessage(error) {
  return error instanceof Error ? error.message : "Unbekannter Fehler";
}

export async function api(path, options = {}) {
  const request = { ...options, headers: { ...(options.headers || {}) } };
  if (request.body && !(request.body instanceof FormData) && !request.headers["Content-Type"]) {
    request.headers["Content-Type"] = "application/json";
  }

  const response = await fetch(path, request);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || `Anfrage fehlgeschlagen (${response.status})`);
  }
  return data;
}

export function readLocalSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem("lokal-rag-settings") || "{}");
    return { ...defaultSettings, ...saved };
  } catch {
    return { ...defaultSettings };
  }
}

export function formatBytes(value) {
  const bytes = Number(value || 0);
  if (!bytes) return "";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / (1024 ** index)).toFixed(index ? 1 : 0)} ${units[index]}`;
}
