/**
 * Dev-server storage API (see ../../vite-plugins/consoleStorage.js). Same-origin, no auth.
 * Results mirror apiFetch: { ok, status, data, error }.
 */
export const STORAGE_FOLDERS = [
  {
    key: "recon_incoming",
    label: "Recon incoming",
    container: "/app/data/reconciliation/incoming",
    hint: "Drop source exports here (.xlsx/.xls/.csv). RA Generate and recon runs read this folder.",
    writable: true,
  },
  {
    key: "recon_output",
    label: "Recon output",
    container: "/app/data/reconciliation/output",
    hint: "Excel workbooks produced by reconciliation runs.",
    writable: false,
  },
  {
    key: "mock_s3",
    label: "Mock S3",
    container: "/app/data/mock_s3",
    hint: "Ask / Explain PDF-DOCX artifacts and recon-chat uploads (bucket/key layout).",
    writable: false,
  },
];

/** Substrings the backend matches (case-insensitive) to map a filename to a recon source. */
export const SOURCE_FILENAME_HINTS = [
  ["interpay", "interpay (master ledger — required for a run)"],
  ["interpush", "interpush"],
  ["ep_remit / ep remit / epremit", "ep_remit"],
  ["ghipss / ghipps", "ghipss"],
  ["tcs", "tcs"],
  ["airteltigo / ar_export / _ar_", "ar_airteltigo"],
  ["voda", "ep_voda"],
];

async function wrap(promise) {
  let res;
  try {
    res = await promise;
  } catch (exc) {
    return { ok: false, status: 0, data: null, error: `Dev server unreachable: ${exc.message}` };
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    /* no body */
  }
  return { ok: res.ok, status: res.status, data, error: res.ok ? null : data?.detail || `HTTP ${res.status}` };
}

export const listFiles = (folder) =>
  wrap(fetch(`/__console/files?folder=${encodeURIComponent(folder)}`));

/** Upload one file; `subdir` (optional, one level) stores it as <folder>/<subdir>/<file>. */
export const uploadFile = (folder, file, subdir = "") => {
  const name = subdir ? `${subdir}/${file.name}` : file.name;
  return wrap(
    fetch(
      `/__console/upload?folder=${encodeURIComponent(folder)}&name=${encodeURIComponent(name)}`,
      { method: "POST", body: file, headers: { "X-Filename": encodeURIComponent(name) } },
    ),
  );
};

export const deleteFile = (folder, relPath) =>
  wrap(
    fetch(
      `/__console/files?folder=${encodeURIComponent(folder)}&name=${encodeURIComponent(relPath)}`,
      { method: "DELETE" },
    ),
  );

/** Department Knowledge folder (read-only): -> { dept, docs: [{ name, title, size, mtime }] } */
export const listKnowledgeDocs = (dept) =>
  wrap(fetch(`/__console/knowledge?dept=${encodeURIComponent(dept)}`));

/** -> { dept, name, title, content } */
export const getKnowledgeDoc = (dept, name) =>
  wrap(
    fetch(
      `/__console/knowledge/file?dept=${encodeURIComponent(dept)}&name=${encodeURIComponent(name)}`,
    ),
  );

export async function uploadMany(folder, files, subdir = "") {
  const out = [];
  for (const f of files) out.push({ name: f.name, ...(await uploadFile(folder, f, subdir)) });
  return out;
}

export function formatBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}
