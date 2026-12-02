/**
 * Minimal API client: bearer auth, refresh-on-401, structured results, blob downloads.
 *
 * Every call resolves to { ok, status, data, error, headers } — it never throws on
 * HTTP errors so pages can render the status badge + raw JSON.
 */

export const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8001").replace(
  /\/$/,
  "",
);

const STORAGE_KEY = "ep-ai-test-console-auth";

const listeners = new Set();

export function loadAuth() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function saveAuth(auth) {
  if (auth) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(auth));
  } else {
    localStorage.removeItem(STORAGE_KEY);
  }
  listeners.forEach((fn) => fn(auth));
}

export function onAuthChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function accessToken() {
  return loadAuth()?.access_token || null;
}

async function tryRefresh() {
  const auth = loadAuth();
  if (!auth?.refresh_token) return false;
  const res = await fetch(`${API_BASE}/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: auth.refresh_token }),
  });
  if (!res.ok) return false;
  const body = await res.json();
  saveAuth({ ...auth, access_token: body.access_token });
  return true;
}

async function parseBody(res) {
  const type = res.headers.get("content-type") || "";
  if (type.includes("application/json")) {
    try {
      return await res.json();
    } catch {
      return null;
    }
  }
  const text = await res.text();
  return text ? { raw: text } : null;
}

function errorMessage(status, data) {
  if (data && typeof data === "object") {
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail)) {
      return data.detail
        .map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`)
        .join("; ");
    }
  }
  return `HTTP ${status}`;
}

/**
 * apiFetch(path, { method, body, formData, query, auth=true, retry=true })
 */
export async function apiFetch(path, options = {}) {
  const { method = "GET", body, formData, query, auth = true, retry = true } = options;
  const url = new URL(`${API_BASE}${path}`);
  if (query) {
    Object.entries(query).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, String(v));
    });
  }
  const headers = {};
  if (auth && accessToken()) headers.Authorization = `Bearer ${accessToken()}`;
  let payload;
  if (formData) {
    payload = formData;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(url, { method, headers, body: payload });
  } catch (exc) {
    return {
      ok: false,
      status: 0,
      data: null,
      error: `Network error: ${exc.message} (is the API running at ${API_BASE}?)`,
      headers: null,
    };
  }

  if (res.status === 401 && auth && retry && accessToken()) {
    const refreshed = await tryRefresh();
    if (refreshed) return apiFetch(path, { ...options, retry: false });
  }

  const data = await parseBody(res);
  return {
    ok: res.ok,
    status: res.status,
    data,
    error: res.ok ? null : errorMessage(res.status, data),
    headers: res.headers,
  };
}

function filenameFromDisposition(header, fallback) {
  if (!header) return fallback;
  const utf = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (utf) return decodeURIComponent(utf[1]);
  const plain = /filename="?([^";]+)"?/i.exec(header);
  return plain ? plain[1] : fallback;
}

/**
 * Download an authenticated binary; triggers a browser save. Returns a result like apiFetch.
 */
export async function downloadFile(path, { query, fallbackName = "download" } = {}) {
  const url = new URL(`${API_BASE}${path}`);
  if (query) {
    Object.entries(query).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, String(v));
    });
  }
  const headers = {};
  if (accessToken()) headers.Authorization = `Bearer ${accessToken()}`;
  let res;
  try {
    res = await fetch(url, { headers });
  } catch (exc) {
    return { ok: false, status: 0, data: null, error: `Network error: ${exc.message}` };
  }
  if (res.status === 401 && accessToken() && (await tryRefresh())) {
    return downloadFile(path, { query, fallbackName });
  }
  if (!res.ok) {
    const data = await parseBody(res);
    return { ok: false, status: res.status, data, error: errorMessage(res.status, data) };
  }
  const blob = await res.blob();
  const filename = filenameFromDisposition(res.headers.get("content-disposition"), fallbackName);
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 2000);
  return {
    ok: true,
    status: res.status,
    data: { filename, size_bytes: blob.size, content_type: blob.type },
    error: null,
  };
}

/** Download when the backend already gave us a relative URL with its own query string. */
export function downloadFromRelativeUrl(relativeUrl, fallbackName) {
  const [path, qs] = relativeUrl.split("?");
  const query = {};
  if (qs) {
    new URLSearchParams(qs).forEach((v, k) => {
      query[k] = v;
    });
  }
  return downloadFile(path, { query, fallbackName });
}
