import React from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { login } from "../../api/endpoints.js";
import { saveAuth } from "../../api/client.js";
import { ADMIN_LOGIN, DEMO_PASSWORD, DEMO_USERS } from "../../demoUsers.js";
import { BRAND } from "../brand.js";
import { useAuth } from "../auth.jsx";

export default function LoginPage() {
  const { auth } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState(null);

  if (auth) return <Navigate to={location.state?.from || "/"} replace />;

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const res = await login(email, password);
    setBusy(false);
    if (res.ok) {
      saveAuth(res.data);
      navigate(location.state?.from || "/", { replace: true });
    } else {
      setError(
        res.status === 401
          ? "That email or password is not right."
          : res.status === 0
            ? "The service is not reachable right now. Please try again shortly."
            : res.error,
      );
    }
  };

  const fill = (em, pw) => {
    setEmail(em);
    setPassword(pw);
    setError(null);
  };

  return (
    <div className="pt-login">
      <aside className="pt-login-hero">
        <div>
          <span className="pt-mark">{BRAND.mark}</span>
          <h1>{BRAND.name}</h1>
          <p>
            Your department's policies, procedures and reports — answered in plain language, with
            the source documents attached.
          </p>
          <ul>
            <li>Ask questions grounded in your department's approved documents</li>
            <li>Receive answers as PDF or Word reports you can share</li>
            <li>Revenue Assurance: run and explain the daily cashout reconciliation</li>
          </ul>
        </div>
        <footer>© {new Date().getFullYear()} {BRAND.company}. Internal use only.</footer>
      </aside>
      <main className="pt-login-form">
        <div className="pt-login-card">
          <h2>Sign in</h2>
          <p>Use your {BRAND.company} work email.</p>
          <form onSubmit={submit}>
            <label className="pt-label">
              Work email
              <input
                className="pt-input"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@emergentpayments.com"
                required
              />
            </label>
            <label className="pt-label">
              Password
              <input
                className="pt-input"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </label>
            {error ? <div className="pt-alert err">{error}</div> : null}
            <button className="pt-btn primary wide" disabled={busy}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
          <details className="pt-demo">
            <summary>Use a demo account</summary>
            <div className="pt-demo-grid">
              <button type="button" onClick={() => fill(ADMIN_LOGIN.email, ADMIN_LOGIN.password)}>
                Platform administrator
              </button>
              {DEMO_USERS.map((u) => (
                <button type="button" key={u.email} onClick={() => fill(u.email, DEMO_PASSWORD)}>
                  {u.label}
                </button>
              ))}
            </div>
          </details>
        </div>
      </main>
    </div>
  );
}
