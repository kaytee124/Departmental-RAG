#!/usr/bin/env node
/**
 * Seed the demo department users (idempotent). Run after up.ps1 has bootstrapped the admin.
 *
 *   node frontend/tools/seed-demo-users.mjs            # API at http://localhost:8001
 *   API_BASE_URL=http://host:port node frontend/tools/seed-demo-users.mjs
 */
import { ADMIN_LOGIN, seedDemoUsers } from "../src/demoUsers.js";

const API = (process.env.API_BASE_URL || "http://localhost:8001").replace(/\/$/, "");

async function call(path, { method = "GET", body, token } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res;
  try {
    res = await fetch(`${API}${path}`, { method, headers, body: body && JSON.stringify(body) });
  } catch (exc) {
    return { ok: false, status: 0, data: null, error: `network: ${exc.message}` };
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    /* empty body */
  }
  const error = res.ok
    ? null
    : typeof data?.detail === "string"
      ? data.detail
      : JSON.stringify(data?.detail ?? data);
  return { ok: res.ok, status: res.status, data, error };
}

const login = await call("/auth/login", { method: "POST", body: ADMIN_LOGIN });
if (!login.ok) {
  console.error(`Admin login failed (${login.status}): ${login.error}`);
  process.exit(1);
}
const token = login.data.access_token;

const api = {
  listDepartments: () => call("/auth/admin/departments", { token }),
  listRoles: () => call("/auth/admin/roles", { token }),
  createUser: (body) => call("/auth/admin/users", { method: "POST", body, token }),
};

const results = await seedDemoUsers(api);
let failed = false;
for (const r of results) {
  if (r.status === "error") failed = true;
  console.log(`${r.status.padEnd(8)} ${r.email}  ${r.detail ?? ""}`);
}
process.exit(failed ? 1 : 0);
