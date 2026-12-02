import React from "react";
import { login } from "../api/endpoints.js";
import { saveAuth, API_BASE } from "../api/client.js";
import { Endpoint, Field, JsonPanel, useAsync } from "../components/ui.jsx";
import { ADMIN_LOGIN, DEMO_PASSWORD, DEMO_USERS } from "../demoUsers.js";

export const QUICK = [
  { label: "Superadmin", ...ADMIN_LOGIN },
  ...DEMO_USERS.map((u) => ({ label: u.label, email: u.email, password: DEMO_PASSWORD })),
];

export default function LoginPage() {
  const [email, setEmail] = React.useState(QUICK[0].email);
  const [password, setPassword] = React.useState(QUICK[0].password);
  const { busy, result, run } = useAsync();

  const submit = async (e) => {
    e.preventDefault();
    const res = await run(() => login(email, password));
    if (res.ok) saveAuth(res.data);
  };

  return (
    <div className="login-wrap">
      <div className="card">
        <h2>
          Sign in <Endpoint method="POST" path="/auth/login" />
        </h2>
        <p className="note">
          API: <span className="inline-code">{API_BASE}</span> (change via{" "}
          <span className="inline-code">VITE_API_BASE_URL</span>)
        </p>
        <div className="quickfill">
          {QUICK.map((q) => (
            <button
              key={q.email}
              className="btn small secondary"
              type="button"
              onClick={() => {
                setEmail(q.email);
                setPassword(q.password);
              }}
            >
              {q.label}
            </button>
          ))}
        </div>
        <form onSubmit={submit}>
          <Field label="Email">
            <input value={email} onChange={(e) => setEmail(e.target.value)} type="email" />
          </Field>
          <Field label="Password">
            <input
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              type="password"
            />
          </Field>
          <button className="btn" disabled={busy}>
            {busy ? "Signing in…" : "Login"}
          </button>
        </form>
        <p className="note">
          Demo users (hr.user, ra.manager, …) are created by{" "}
          <span className="inline-code">frontend/docker/up.ps1</span> or the "Seed demo users"
          button on Health & tools (as Superadmin).
        </p>
        <JsonPanel result={result} />
        <a className="btn small secondary" href="/" style={{ textDecoration: "none" }}>
          ← Back to the staff portal
        </a>
      </div>
    </div>
  );
}
