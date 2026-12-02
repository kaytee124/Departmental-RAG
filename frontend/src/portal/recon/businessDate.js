/**
 * Browser-side mirror of app/revenue_assurance/ingestion/source_detector.py.
 *
 * Used to pre-fill the business date of an upload batch before the files are
 * staged; the backend applies the same rules server-side, so a mismatch only
 * ever changes the suggested default, never the recorded run date.
 */

// Default RECON_FILENAME_PATTERNS (substring -> source, longest match wins).
export const SOURCE_PATTERNS = {
  interpay: ["interpay"],
  interpush: ["interpush"],
  ep_remit: ["ep_remit", "ep remit", "epremit"],
  ghipss: ["ghipss", "ghipps"],
  tcs: ["tcs"],
  ar_airteltigo: ["airteltigo", "ar_export", "_ar_"],
  ep_voda: ["voda"],
};

export const SOURCE_LABELS = {
  interpay: "Interpay",
  interpush: "Interpush",
  ep_remit: "EP Remit",
  ghipss: "GHIPSS",
  tcs: "TCS",
  ar_airteltigo: "AirtelTigo",
  ep_voda: "EP Voda",
};

const SUPPORTED_EXT = new Set([".xlsx", ".xlsm", ".xls", ".csv"]);

export function isSupportedFile(name) {
  const lower = String(name || "").toLowerCase();
  if (lower.startsWith("~$")) return false;
  const dot = lower.lastIndexOf(".");
  return dot >= 0 && SUPPORTED_EXT.has(lower.slice(dot));
}

export function detectSource(name) {
  const lower = String(name || "").toLowerCase();
  let best = null;
  for (const [key, patterns] of Object.entries(SOURCE_PATTERNS)) {
    for (const p of patterns) {
      if (lower.includes(p) && (!best || p.length > best[0])) best = [p.length, key];
    }
  }
  return best ? best[1] : null;
}

// Interpay range exports are month-first: "Interpay 11_05_2026_to_11_05_2026.xlsx" is 5 Nov.
const RANGE_MDY = /(\d{2})_(\d{2})_(\d{4})_to_(\d{2})_(\d{2})_(\d{4})/;

const DATE_REGEXES = [
  [/(\d{4})-(\d{2})-(\d{2})/, ["y", "m", "d"]],
  [/(\d{2})_(\d{2})_(\d{4})/, ["d", "m", "y"]],
  [/(\d{2})-(\d{2})-(\d{4})/, ["d", "m", "y"]],
  [/(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)/, ["d", "m", "y"]],
  [/(?<!\d)(\d{4})(\d{2})(\d{2})(?:\d{6})?(?!\d)/, ["y", "m", "d"]],
];

function makeDate(y, m, d) {
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

/**
 * The `MM_DD_YYYY_to_MM_DD_YYYY` window of an Interpay range export as
 * `{ start, end, days }` (ISO dates, inclusive day count), or null when the
 * name carries no range. A weekly export spans more than one day.
 */
export function extractDateRange(name) {
  const m = RANGE_MDY.exec(String(name || ""));
  if (!m) return null;
  const start = makeDate(Number(m[3]), Number(m[1]), Number(m[2]));
  const end = makeDate(Number(m[6]), Number(m[4]), Number(m[5]));
  if (!start || !end) return null;
  const [lo, hi] = start <= end ? [start, end] : [end, start];
  const days = Math.round((Date.parse(`${hi}T00:00:00Z`) - Date.parse(`${lo}T00:00:00Z`)) / 86400000) + 1;
  return { start: lo, end: hi, days };
}

/** Suggested run type for a batch: "weekly" when its Interpay export spans > 1 day. */
export function suggestRunType(files) {
  const names = Array.from(files || []).map((f) => (typeof f === "string" ? f : f.name));
  for (const n of names) {
    if (detectSource(n) !== "interpay") continue;
    const range = extractDateRange(n);
    if (range && range.days > 1) return "weekly";
  }
  return "daily";
}

/** Pull a business date (ISO string YYYY-MM-DD) out of a file or folder name, or null. */
export function extractBusinessDate(name) {
  const text = String(name || "");
  const range = RANGE_MDY.exec(text);
  if (range) {
    const iso = makeDate(Number(range[3]), Number(range[1]), Number(range[2]));
    if (iso) return iso;
  }
  for (const [re, order] of DATE_REGEXES) {
    const m = re.exec(text);
    if (!m) continue;
    const parts = Object.fromEntries(order.map((k, i) => [k, Number(m[i + 1])]));
    const iso = makeDate(parts.y, parts.m, parts.d);
    if (iso) return iso;
  }
  return null;
}

/**
 * Default business date for an upload batch: the dropped folder's name if it
 * carries a date, else the Interpay export's date, else null (staff must pick).
 */
export function batchDateFor(folderName, files) {
  const fromFolder = folderName ? extractBusinessDate(folderName) : null;
  if (fromFolder) return fromFolder;
  const names = Array.from(files || [])
    .map((f) => (typeof f === "string" ? f : f.name))
    .sort();
  for (const n of names) {
    if (detectSource(n) === "interpay") {
      const d = extractBusinessDate(n);
      if (d) return d;
    }
  }
  return null;
}

/** ISO date -> batch folder name "DD.MM.YYYY" (what the backend reads back as the run date). */
export function toBatchFolder(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
  return m ? `${m[3]}.${m[2]}.${m[1]}` : "";
}

/**
 * Group a flat `[{ relPath, name, size, mtime }]` listing of recon_incoming into
 * batches: `[{ folder, date, files, sources, range, spanDays, runType }]`,
 * newest date first. `range`/`spanDays` come from the Interpay export's
 * `_to_` window (null/1 when absent) and `runType` is the suggested
 * "daily"/"weekly". Loose files at the root are grouped under folder "" with
 * their own filename dates.
 */
export function groupBatches(files) {
  const byFolder = new Map();
  for (const f of files || []) {
    const parts = f.relPath.split("/");
    const folder = parts.length > 1 ? parts[0] : "";
    const name = parts[parts.length - 1];
    if (!byFolder.has(folder)) byFolder.set(folder, []);
    byFolder.get(folder).push({ ...f, name });
  }
  const out = [];
  for (const [folder, list] of byFolder) {
    const detected = list.filter((f) => isSupportedFile(f.name) && detectSource(f.name));
    const date = folder ? batchDateFor(folder, detected) : null;
    const sources = [...new Set(detected.map((f) => detectSource(f.name)))];
    const interpay = detected.find((f) => detectSource(f.name) === "interpay");
    const range = interpay ? extractDateRange(interpay.name) : null;
    out.push({
      folder,
      date,
      files: list,
      sources,
      range,
      spanDays: range ? range.days : 1,
      runType: suggestRunType(detected),
    });
  }
  return out.sort((a, b) => {
    if (a.folder === "") return 1;
    if (b.folder === "") return -1;
    return (b.date || "") < (a.date || "") ? -1 : 1;
  });
}
