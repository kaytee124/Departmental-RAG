import React from "react";
import { Link } from "react-router-dom";
import {
  assistantListConversations,
  listDepartments,
  listRoles,
  listPermissions,
  reconListRuns,
} from "../../api/endpoints.js";
import { useAuth } from "../auth.jsx";
import { departmentLabel, firstName, formatDate, formatDateTime } from "../brand.js";
import { Card, EmptyState, Page, Pill, StatusPill } from "../components.jsx";
import { conversationFromApi } from "../assistant/store.js";
import { loadReports } from "../reportsStore.js";
import { RunTypePill, flagLabel } from "./ReconciliationPage.jsx";

function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

const TileIcon = ({ d }) => (
  <span className="pt-tile-icon">
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  </span>
);

const I = {
  chat: "M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z",
  book: "M4 4h7a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H4zM20 4h-7a3 3 0 0 0-3 3v13a2 2 0 0 1 2-2h8z",
  file: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h6",
  recon: "M4 7h16M4 12h10M4 17h7M18 15l2 2 4-4",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8",
  building: "M3 21h18M5 21V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16M9 7h2M13 7h2M9 11h2M13 11h2",
  key: "M21 2l-2 2m-7.6 7.6a5 5 0 1 1-7.1 7.1 5 5 0 0 1 7.1-7.1zm0 0L19 3m-3 3l2 2",
};

function StaffHome() {
  const { user, department, isRA, can } = useAuth();
  const [convs, setConvs] = React.useState([]);
  const reports = React.useMemo(() => loadReports(user).slice(0, 5), [user]);
  const [latestRun, setLatestRun] = React.useState(null);

  React.useEffect(() => {
    assistantListConversations().then((res) => {
      if (res.ok) setConvs(res.data.slice(0, 5).map(conversationFromApi));
    });
  }, [user]);

  React.useEffect(() => {
    if (!isRA) return;
    reconListRuns(1).then((res) => {
      if (res.ok && res.data.length) setLatestRun(res.data[0]);
    });
  }, [isRA]);

  const flags = Object.entries(latestRun?.flags_summary || {}).filter(([, v]) => v);

  return (
    <Page
      title={`${greeting()}, ${firstName(user)}`}
      subtitle={`${departmentLabel(department)} · ${can(`${department}.generate_reports`) ? "Manager access" : "Staff access"}`}
    >
      <div className={`pt-grid-${isRA ? 3 : 3}`} style={{ marginBottom: "1rem" }}>
        <Link to="/assistant" className="pt-tile">
          <TileIcon d={I.chat} />
          <strong>Ask the assistant</strong>
          <span>Questions answered from {departmentLabel(department)} documents</span>
        </Link>
        <Link to="/library" className="pt-tile">
          <TileIcon d={I.book} />
          <strong>Knowledge library</strong>
          <span>Browse the policies and procedures the assistant uses</span>
        </Link>
        {isRA ? (
          <Link to="/reconciliation" className="pt-tile">
            <TileIcon d={I.recon} />
            <strong>Reconciliation</strong>
            <span>Upload exports, run the daily cashout check, download the workbook</span>
          </Link>
        ) : (
          <Link to="/reports" className="pt-tile">
            <TileIcon d={I.file} />
            <strong>My reports</strong>
            <span>PDF and Word reports you have generated</span>
          </Link>
        )}
      </div>

      {isRA ? (
        <Card
          title="Latest reconciliation run"
          actions={<Link className="pt-btn small" to="/reconciliation">All runs</Link>}
        >
          {latestRun ? (
            <div className="pt-row" style={{ justifyContent: "space-between" }}>
              <div>
                <div className="pt-row">
                  <Link to={`/reconciliation/runs/${latestRun.id}`}>
                    <strong>Run #{latestRun.id}</strong>
                  </Link>
                  <span className="pt-muted">{formatDate(latestRun.run_date)}</span>
                  <RunTypePill runType={latestRun.run_type} />
                  <StatusPill status={latestRun.status} />
                </div>
                <div className="pt-pills" style={{ marginTop: "0.5rem" }}>
                  {flags.length ? (
                    flags.map(([k, v]) => (
                      <Pill key={k} tone="warn">
                        {flagLabel(k)} · {v}
                      </Pill>
                    ))
                  ) : (
                    <span className="pt-muted pt-small">No flags raised</span>
                  )}
                </div>
              </div>
              <Link className="pt-btn" to={`/reconciliation/runs/${latestRun.id}`}>
                Open run
              </Link>
            </div>
          ) : (
            <EmptyState>No reconciliation has been run yet.</EmptyState>
          )}
        </Card>
      ) : null}

      <div className="pt-grid-2">
        <Card title="Recent conversations" actions={<Link className="pt-link small" to="/assistant">Open assistant</Link>}>
          {convs.length ? (
            <ul className="pt-list">
              {convs.map((c) => (
                <li key={c.id}>
                  <Link to={`/assistant/${c.id}`}>{c.title}</Link>
                  <small>{formatDateTime(c.updatedAt || c.createdAt)}</small>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState>You have not asked anything yet.</EmptyState>
          )}
        </Card>
        <Card title="Recent reports" actions={<Link className="pt-link small" to="/reports">All reports</Link>}>
          {reports.length ? (
            <ul className="pt-list">
              {reports.map((r) => (
                <li key={r.id}>
                  <Link to="/reports">
                    <Pill tone="accent">{r.kind.toUpperCase()}</Pill> {r.title}
                  </Link>
                  <small>{formatDateTime(r.createdAt)}</small>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState>Reports you generate will be listed here.</EmptyState>
          )}
        </Card>
      </div>
    </Page>
  );
}

function AdminHomeSummary() {
  const { user } = useAuth();
  const [counts, setCounts] = React.useState(null);
  React.useEffect(() => {
    Promise.all([listDepartments(), listRoles(), listPermissions()]).then(([d, r, p]) => {
      setCounts({
        departments: d.ok ? d.data.filter((x) => x.is_active).length : "–",
        roles: r.ok ? r.data.length : "–",
        permissions: p.ok ? p.data.length : "–",
        deptList: d.ok ? d.data : [],
      });
    });
  }, []);

  return (
    <Page
      title={`${greeting()}, ${firstName(user)}`}
      subtitle="Platform administration · manage who can use Emergent AI and what they can see"
    >
      <div className="pt-grid-3" style={{ marginBottom: "1rem" }}>
        <div className="pt-card pt-stat">
          <strong>{counts?.departments ?? "…"}</strong>
          <span>Active departments</span>
        </div>
        <div className="pt-card pt-stat">
          <strong>{counts?.roles ?? "…"}</strong>
          <span>Roles</span>
        </div>
        <div className="pt-card pt-stat">
          <strong>{counts?.permissions ?? "…"}</strong>
          <span>Permissions in catalogue</span>
        </div>
      </div>
      <div className="pt-grid-3" style={{ marginBottom: "1rem" }}>
        <Link to="/admin/users" className="pt-tile">
          <TileIcon d={I.users} />
          <strong>Users</strong>
          <span>Add staff accounts and assign them to a department and role</span>
        </Link>
        <Link to="/admin/departments" className="pt-tile">
          <TileIcon d={I.building} />
          <strong>Departments</strong>
          <span>Create departments and control which have the assistant enabled</span>
        </Link>
        <Link to="/admin/roles" className="pt-tile">
          <TileIcon d={I.key} />
          <strong>Roles & access</strong>
          <span>Decide what each role can read, generate and manage</span>
        </Link>
      </div>
      <Card title="Departments">
        {counts?.deptList?.length ? (
          <ul className="pt-list">
            {counts.deptList.map((d) => (
              <li key={d.id}>
                <span>
                  <strong>{d.display_name}</strong>{" "}
                  <span className="pt-muted pt-small">{d.description}</span>
                </span>
                <span className="pt-pills">
                  {d.rag_enabled ? <Pill tone="accent">assistant on</Pill> : <Pill tone="muted">assistant off</Pill>}
                  {!d.is_active ? <Pill tone="err">inactive</Pill> : null}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState>Loading departments…</EmptyState>
        )}
      </Card>
    </Page>
  );
}

export default function HomePage() {
  const { isAdmin } = useAuth();
  return isAdmin ? <AdminHomeSummary /> : <StaffHome />;
}
