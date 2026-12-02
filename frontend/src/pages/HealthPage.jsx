import React from "react";
import {
  createUser,
  health,
  healthReady,
  listDepartments,
  listRoles,
  rawRequest,
  refresh,
} from "../api/endpoints.js";
import { loadAuth, saveAuth } from "../api/client.js";
import { DEMO_PASSWORD, DEMO_USERS, seedDemoUsers } from "../demoUsers.js";
import { Endpoint, Field, JsonPanel, useAsync } from "../components/ui.jsx";

export default function HealthPage({ auth }) {
  const live = useAsync();
  const ready = useAsync();
  const refreshRes = useAsync();
  const raw = useAsync();
  const [seedBusy, setSeedBusy] = React.useState(false);
  const [seedResults, setSeedResults] = React.useState(null);

  const doSeed = async () => {
    setSeedBusy(true);
    try {
      setSeedResults(await seedDemoUsers({ listDepartments, listRoles, createUser }));
    } finally {
      setSeedBusy(false);
    }
  };

  const [method, setMethod] = React.useState("GET");
  const [path, setPath] = React.useState("/health");
  const [body, setBody] = React.useState("");
  const [parseError, setParseError] = React.useState(null);

  const doRefresh = async () => {
    const auth = loadAuth();
    const res = await refreshRes.run(() => refresh(auth?.refresh_token));
    if (res.ok) saveAuth({ ...auth, access_token: res.data.access_token });
  };

  const sendRaw = async () => {
    setParseError(null);
    let parsed;
    if (body.trim()) {
      try {
        parsed = JSON.parse(body);
      } catch (exc) {
        setParseError(`Body is not valid JSON: ${exc.message}`);
        return;
      }
    }
    await raw.run(() => rawRequest(method, path, parsed));
  };

  return (
    <div>
      <div className="page-head">
        <h2>Health & tools</h2>
        <p>Probes, token refresh, and a raw request tool for anything not covered by a page.</p>
      </div>
      <div className="grid-2">
        <div className="card">
          <h2>
            Liveness <Endpoint method="GET" path="/health" />
          </h2>
          <button className="btn" onClick={() => live.run(health)} disabled={live.busy}>
            Call
          </button>
          <JsonPanel result={live.result} />
        </div>
        <div className="card">
          <h2>
            Readiness <Endpoint method="GET" path="/health/ready" />
          </h2>
          <button className="btn" onClick={() => ready.run(healthReady)} disabled={ready.busy}>
            Call
          </button>
          <JsonPanel result={ready.result} />
        </div>
      </div>
      <div className="card">
        <h2>Seed demo users</h2>
        <p className="note">
          Creates the department accounts used by the Login quick-fill (password{" "}
          <span className="inline-code">{DEMO_PASSWORD}</span>) via{" "}
          <span className="inline-code">POST /auth/admin/users</span>. Idempotent — existing
          emails are reported as <em>exists</em>. Requires the Superadmin session.
        </p>
        <div className="chips" style={{ marginBottom: "0.5rem" }}>
          {DEMO_USERS.map((u) => (
            <span key={u.email} className="chip">
              {u.email} · {u.department}/{u.role}
            </span>
          ))}
        </div>
        <button
          className="btn"
          onClick={doSeed}
          disabled={seedBusy || (auth?.identity?.department ?? null) !== null}
        >
          {seedBusy ? "Seeding…" : "Seed demo users"}
        </button>
        {seedResults ? (
          <table className="data" style={{ marginTop: "0.5rem" }}>
            <tbody>
              {seedResults.map((r) => (
                <tr key={r.email}>
                  <td>
                    <span
                      className={`badge ${
                        r.status === "created" ? "ok" : r.status === "exists" ? "info" : "err"
                      }`}
                    >
                      {r.status}
                    </span>
                  </td>
                  <td>{r.email}</td>
                  <td className="note">{r.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </div>
      <div className="card">
        <h2>
          Refresh access token <Endpoint method="POST" path="/auth/refresh" />
        </h2>
        <p className="note">Uses the stored refresh token; replaces the stored access token.</p>
        <button className="btn" onClick={doRefresh} disabled={refreshRes.busy}>
          Refresh
        </button>
        <JsonPanel result={refreshRes.result} />
      </div>
      <div className="card">
        <h2>Raw request (bearer attached when logged in)</h2>
        <div className="row">
          <Field label="Method">
            <select value={method} onChange={(e) => setMethod(e.target.value)}>
              {["GET", "POST", "PATCH", "PUT", "DELETE"].map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </Field>
          <Field label="Path">
            <input value={path} onChange={(e) => setPath(e.target.value)} />
          </Field>
        </div>
        <Field label="JSON body (optional)">
          <textarea value={body} onChange={(e) => setBody(e.target.value)} />
        </Field>
        {parseError ? <p className="note err">{parseError}</p> : null}
        <button className="btn" onClick={sendRaw} disabled={raw.busy}>
          Send
        </button>
        <JsonPanel result={raw.result} />
      </div>
    </div>
  );
}
