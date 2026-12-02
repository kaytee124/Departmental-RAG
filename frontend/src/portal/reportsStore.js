/**
 * "My reports" — every downloadable file the user produced in this browser.
 * localStorage, one key per user.
 *
 * report: {
 *   id, createdAt, kind: "pdf"|"docx"|"xlsx", title, filename,
 *   source: "assistant"|"reconciliation",
 *   // for pdf/docx produced by Ask / Explain:
 *   department, s3_path,
 *   // for reconciliation workbooks:
 *   runId, runDate,
 *   conversationId?  (link back to the chat)
 * }
 */
const PREFIX = "ep-ai-reports:";

export function loadReports(userKey) {
  try {
    const raw = localStorage.getItem(PREFIX + userKey);
    const parsed = raw ? JSON.parse(raw) : null;
    if (Array.isArray(parsed)) return parsed;
  } catch {
    /* reset */
  }
  return [];
}

function save(userKey, list) {
  localStorage.setItem(PREFIX + userKey, JSON.stringify(list));
  window.dispatchEvent(new CustomEvent("ep-ai-reports-changed", { detail: { userKey } }));
}

export function addReport(userKey, report) {
  const list = loadReports(userKey);
  const dedupeKey = report.s3_path || (report.runId ? `run:${report.runId}` : null);
  if (dedupeKey && list.some((r) => (r.s3_path || (r.runId ? `run:${r.runId}` : null)) === dedupeKey)) {
    return list;
  }
  const next = [
    {
      id: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`,
      createdAt: new Date().toISOString(),
      ...report,
    },
    ...list,
  ];
  save(userKey, next);
  return next;
}

export function removeReport(userKey, id) {
  const next = loadReports(userKey).filter((r) => r.id !== id);
  save(userKey, next);
  return next;
}

export function onReportsChange(handler) {
  window.addEventListener("ep-ai-reports-changed", handler);
  return () => window.removeEventListener("ep-ai-reports-changed", handler);
}
