import React from "react";
import { Link } from "react-router-dom";
import { loadAuth, onAuthChange, saveAuth, API_BASE } from "./api/client.js";
import LoginPage from "./pages/LoginPage.jsx";
import HealthPage from "./pages/HealthPage.jsx";
import AdminUsersPage from "./pages/AdminUsersPage.jsx";
import AdminDepartmentsPage from "./pages/AdminDepartmentsPage.jsx";
import AdminRbacPage from "./pages/AdminRbacPage.jsx";
import KnowledgePage from "./pages/KnowledgePage.jsx";
import AgentsPage from "./pages/AgentsPage.jsx";
import GeneratePage from "./pages/GeneratePage.jsx";
import ReconPage from "./pages/ReconPage.jsx";
import ReconChatPage from "./pages/ReconChatPage.jsx";
import StoragePage from "./pages/StoragePage.jsx";
import { Chips } from "./components/ui.jsx";

const NAV = [
  {
    group: "General",
    items: [
      { id: "health", label: "Health & tools", Page: HealthPage },
      { id: "storage", label: "Storage (uploads)", Page: StoragePage },
    ],
  },
  {
    group: "Admin (Superadmin)",
    items: [
      { id: "admin-users", label: "Users", Page: AdminUsersPage },
      { id: "admin-departments", label: "Departments", Page: AdminDepartmentsPage },
      { id: "admin-rbac", label: "Roles & permissions", Page: AdminRbacPage },
    ],
  },
  {
    group: "Department",
    items: [
      { id: "knowledge", label: "Knowledge: Search / Ask", Page: KnowledgePage },
      { id: "agents", label: "Agents", Page: AgentsPage },
      { id: "generate", label: "Generate", Page: GeneratePage },
    ],
  },
  {
    group: "Revenue Assurance",
    items: [
      { id: "recon", label: "Reconciliation + Layer 2", Page: ReconPage },
      { id: "recon-chat", label: "Recon chat (stub S3)", Page: ReconChatPage },
    ],
  },
];

const ALL_PAGES = NAV.flatMap((g) => g.items);

/**
 * Developer test console. Mounted at /console/* by the portal router; the staff-facing
 * portal lives at / and never links here.
 */
export default function App() {
  const [auth, setAuth] = React.useState(loadAuth());
  const [active, setActive] = React.useState(
    () => localStorage.getItem("ep-ai-test-console-tab") || "health",
  );

  React.useEffect(() => onAuthChange(setAuth), []);
  React.useEffect(() => {
    localStorage.setItem("ep-ai-test-console-tab", active);
  }, [active]);

  if (!auth) return <LoginPage />;

  const Page = (ALL_PAGES.find((p) => p.id === active) || ALL_PAGES[0]).Page;
  const identity = auth.identity || {};

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          EP-AI Test Console
          <small>{API_BASE}</small>
        </div>
        <Link className="btn small secondary" to="/" style={{ textAlign: "center", textDecoration: "none" }}>
          ← Open staff portal
        </Link>
        {NAV.map((group) => (
          <React.Fragment key={group.group}>
            <div className="nav-group">{group.group}</div>
            {group.items.map((item) => (
              <button
                key={item.id}
                className={`nav-btn${active === item.id ? " active" : ""}`}
                onClick={() => setActive(item.id)}
              >
                {item.label}
              </button>
            ))}
          </React.Fragment>
        ))}
        <div className="identity">
          <div>
            <strong>{identity.user || "?"}</strong>
          </div>
          <div>dept: {identity.department ?? "null (Superadmin)"}</div>
          <div>role: {identity.role}</div>
          <div style={{ marginTop: 6 }}>
            <Chips items={identity.permissions} />
          </div>
          <button
            className="btn small secondary"
            style={{ marginTop: 8 }}
            onClick={() => saveAuth(null)}
          >
            Log out
          </button>
        </div>
      </aside>
      <main className="main">
        <Page auth={auth} />
      </main>
    </div>
  );
}
