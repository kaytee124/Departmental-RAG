/**
 * One function per backend endpoint. All return apiFetch results.
 */
import { apiFetch, downloadFile, downloadFromRelativeUrl } from "./client.js";

// ---------- health ----------
export const health = () => apiFetch("/health", { auth: false });
export const healthReady = () => apiFetch("/health/ready", { auth: false });

// ---------- auth ----------
export const login = (email, password) =>
  apiFetch("/auth/login", { method: "POST", body: { email, password }, auth: false });
export const refresh = (refresh_token) =>
  apiFetch("/auth/refresh", { method: "POST", body: { refresh_token }, auth: false, retry: false });

// ---------- admin: users ----------
export const createUser = (body) => apiFetch("/auth/admin/users", { method: "POST", body });
export const updateUser = (userId, body) =>
  apiFetch(`/auth/admin/users/${userId}`, { method: "PATCH", body });

// ---------- admin: departments ----------
export const listDepartments = () => apiFetch("/auth/admin/departments");
export const createDepartment = (body) =>
  apiFetch("/auth/admin/departments", { method: "POST", body });
export const updateDepartment = (departmentId, body) =>
  apiFetch(`/auth/admin/departments/${departmentId}`, { method: "PATCH", body });

// ---------- admin: rbac ----------
export const listRoles = (department) =>
  apiFetch("/auth/admin/roles", { query: department ? { department } : undefined });
export const createRole = (body) => apiFetch("/auth/admin/roles", { method: "POST", body });
export const listPermissions = () => apiFetch("/auth/admin/permissions");
export const grantPermissions = (roleId, permission_keys) =>
  apiFetch(`/auth/admin/roles/${roleId}/permissions`, {
    method: "POST",
    body: { permission_keys },
  });
export const applyTemplate = (roleId, template) =>
  apiFetch(`/auth/admin/roles/${roleId}/apply-template`, { method: "POST", body: { template } });
export const revokePermission = (roleId, permissionKey) =>
  apiFetch(`/auth/admin/roles/${roleId}/permissions/${encodeURIComponent(permissionKey)}`, {
    method: "DELETE",
  });

export const PERMISSION_TEMPLATES = [
  "finance_fullaccess",
  "revenue_assurance_fullaccess",
  "hr_fullaccess",
  "bd_fullaccess",
  "compliance_fullaccess",
  "audit_fullaccess",
];

// ---------- agents ----------
export const agentQuery = (department, query) =>
  apiFetch(`/agents/${department}/query`, { method: "POST", body: { query } });
export const agentSendEmail = (department) =>
  apiFetch(`/agents/${department}/actions/send_email`, { method: "POST" });

// ---------- knowledge ----------
export const knowledgeSearch = (department, query, top_k = 5) =>
  apiFetch(`/knowledge/${department}/search`, { method: "POST", body: { query, top_k } });
export const knowledgeAsk = (department, query, top_k = 8, llm = "ollama") =>
  apiFetch(`/knowledge/${department}/ask`, { method: "POST", body: { query, top_k, llm } });
export const downloadKnowledgeArtifact = (department, s3Path, fallbackName) =>
  downloadFile(`/knowledge/${department}/artifacts/download`, {
    query: { path: s3Path },
    fallbackName,
  });

// ---------- assistant: server-side conversations ----------
const ASSISTANT = "/assistant/conversations";
export const assistantListConversations = () => apiFetch(ASSISTANT);
/** context: null | { type: "run", run_id } | { type: "doc", name, title } */
export const assistantCreateConversation = (context = null, title) =>
  apiFetch(ASSISTANT, {
    method: "POST",
    body: { ...(context ? { context } : {}), ...(title ? { title } : {}) },
  });
export const assistantGetConversation = (conversationId) => apiFetch(`${ASSISTANT}/${conversationId}`);
export const assistantUpdateConversation = (conversationId, body) =>
  apiFetch(`${ASSISTANT}/${conversationId}`, { method: "PATCH", body });
export const assistantDeleteConversation = (conversationId) =>
  apiFetch(`${ASSISTANT}/${conversationId}`, { method: "DELETE" });
/** body: { query, top_k?, sample_per_type? } or { mode: "explain", output_kind } (run chats). */
export const assistantSendMessage = (conversationId, body) =>
  apiFetch(`${ASSISTANT}/${conversationId}/messages`, { method: "POST", body });
/** Re-answers a user message; returns the existing reply if one already completed. */
export const assistantRetryMessage = (conversationId, userMessageId) =>
  apiFetch(`${ASSISTANT}/${conversationId}/messages/${userMessageId}/retry`, { method: "POST" });

// ---------- departments: generate ----------
const runBody = (run_date, run_type, report_kind) => ({
  ...(run_date ? { run_date } : {}),
  ...(run_type ? { run_type } : {}),
  ...(report_kind ? { report_kind } : {}),
});
export const generateReport = (department, run_date, run_type) =>
  apiFetch(`/departments/${department}/generate`, {
    method: "POST",
    body: runBody(run_date, run_type),
  });

// ---------- revenue assurance: reconciliation ----------
const RECON = "/revenue-assurance/reconciliation";
export const RUN_TYPES = ["daily", "weekly"];
export const REPORT_KINDS = ["cashout", "summary", "status_update"];
/** Starts a run; the API answers 202 with status "running". Poll reconGetRun until it settles. */
export const reconRun = (run_date, run_type, { wait = false, report_kind } = {}) =>
  apiFetch(`${RECON}/run`, {
    method: "POST",
    body: { ...runBody(run_date, run_type, report_kind), ...(wait ? { wait: true } : {}) },
  });
export const reconListRuns = (limit = 50) => apiFetch(`${RECON}/runs`, { query: { limit } });
export const reconGetRun = (runId) => apiFetch(`${RECON}/runs/${runId}`);
export const reconCancelRun = (runId) =>
  apiFetch(`${RECON}/runs/${runId}/cancel`, { method: "POST" });
/** Terminal run states — anything else is still in progress. */
export const RUN_SETTLED = new Set(["completed", "failed", "cancelled"]);
// Runs that can still be stopped with POST /runs/{id}/cancel.
export const RUN_ACTIVE = new Set(["queued", "running"]);
export const reconFlags = (runId, { flag_type, source, limit = 50, offset = 0 } = {}) =>
  apiFetch(`${RECON}/runs/${runId}/flags`, {
    query: {
      ...(flag_type ? { flag_type } : {}),
      ...(source ? { source } : {}),
      limit,
      offset,
    },
  });
export const reconDownloadReport = (runId) =>
  downloadFile(`${RECON}/runs/${runId}/report`, { fallbackName: `CASHOUT_RECON_run${runId}.xlsx` });
export const reconDownloadSummaryReport = (runId) =>
  downloadFile(`${RECON}/runs/${runId}/reports/summary`, {
    fallbackName: `MERCHANT_OVA_SUMMARY_run${runId}.xlsx`,
  });
export const reconDownloadStatusUpdateReport = (runId) =>
  downloadFile(`${RECON}/runs/${runId}/reports/status-update`, {
    fallbackName: `MERCHANT_OVA_STATUS_run${runId}.xlsx`,
  });
export const reconExplain = (runId, body) =>
  apiFetch(`${RECON}/runs/${runId}/explain`, { method: "POST", body });
export const reconAsk = (runId, body) =>
  apiFetch(`${RECON}/runs/${runId}/ask`, { method: "POST", body });

// ---------- revenue assurance: recon chat ----------
const CHAT = "/revenue-assurance";
export const chatCreate = () => apiFetch(`${CHAT}/chats`, { method: "POST" });
export const chatGet = (chatId) => apiFetch(`${CHAT}/chats/${chatId}`);
export const chatRegisterFiles = (chatId, files) =>
  apiFetch(`${CHAT}/chats/${chatId}/files`, { method: "POST", body: { files } });
export const chatUpload = (chatId, sourceKey, file) => {
  const fd = new FormData();
  fd.append("source_key", sourceKey);
  fd.append("file", file);
  return apiFetch(`${CHAT}/chats/${chatId}/upload`, { method: "POST", formData: fd });
};
export const chatGenerateReport = (chatId, body) =>
  apiFetch(`${CHAT}/chats/${chatId}/generate-report`, { method: "POST", body });
export const chatGetArtifact = (chatId) => apiFetch(`${CHAT}/chats/${chatId}/artifact`);
export const downloadArtifactByPath = (s3Path, fallbackName) =>
  downloadFile(`${CHAT}/artifacts/download`, { query: { path: s3Path }, fallbackName });

// ---------- generic ----------
export const downloadRelative = downloadFromRelativeUrl;
export const rawRequest = (method, path, body) =>
  apiFetch(path, { method, body: body === undefined ? undefined : body });

export const SOURCE_KEYS = [
  "interpay",
  "interpush",
  "ep_remit",
  "ghipss",
  "tcs",
  "ar_airteltigo",
  "ep_voda",
];

export const SEED_DEPARTMENTS = ["finance", "revenue_assurance", "hr", "bd", "compliance", "audit"];
