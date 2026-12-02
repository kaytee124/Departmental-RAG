import React from "react";
import {
  PERMISSION_TEMPLATES,
  applyTemplate,
  createRole,
  grantPermissions,
  listDepartments,
  listPermissions,
  listRoles,
  revokePermission,
} from "../../../api/endpoints.js";
import { Alert, Card, DataTable, EmptyState, Field, Page, Pill } from "../../components.jsx";

/** "revenue_assurance.generate_reports" -> "Generate reports" */
function permLabel(key) {
  const action = key.split(".").slice(1).join(".");
  return action.replace(/[._]+/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

function permScope(key) {
  return key.split(".")[0];
}

export default function RolesPage() {
  const [roles, setRoles] = React.useState([]);
  const [perms, setPerms] = React.useState([]);
  const [departments, setDepartments] = React.useState([]);
  const [filter, setFilter] = React.useState("");
  const [selected, setSelected] = React.useState(null);
  const [msg, setMsg] = React.useState(null);
  const [tpl, setTpl] = React.useState(PERMISSION_TEMPLATES[0]);
  const [form, setForm] = React.useState({ name: "", department_id: "", description: "" });
  const [createMsg, setCreateMsg] = React.useState(null);
  const [busy, setBusy] = React.useState(false);

  const reload = React.useCallback(async () => {
    const res = await listRoles(filter || undefined);
    if (res.ok) {
      setRoles(res.data);
      setSelected((s) => (s ? res.data.find((r) => r.id === s.id) || s : s));
    }
  }, [filter]);

  React.useEffect(() => {
    reload();
  }, [reload]);

  React.useEffect(() => {
    listPermissions().then((r) => r.ok && setPerms(r.data));
    listDepartments().then((r) => r.ok && setDepartments(r.data));
  }, []);

  const deptLabel = (key) => departments.find((d) => d.key === key)?.display_name || key || "All departments";

  const apply = async (fn, okText) => {
    setMsg(null);
    const res = await fn();
    if (res.ok) {
      setSelected(res.data);
      setMsg({ ok: true, text: okText });
      reload();
    } else {
      setMsg({ ok: false, text: res.status === 409 ? "That template belongs to a different department." : res.error });
    }
  };

  const available = selected
    ? perms.filter((p) => !selected.permissions.includes(p.key))
    : [];
  const grouped = available.reduce((acc, p) => {
    const scope = permScope(p.key);
    (acc[scope] = acc[scope] || []).push(p);
    return acc;
  }, {});
  // Department-specific permissions for the selected role's department first, then global/admin.
  const scopesOrdered = Object.keys(grouped).sort((a, b) => {
    const pri = (s) => (s === selected?.department ? 0 : s === "admin" ? 1 : 2);
    return pri(a) - pri(b) || a.localeCompare(b);
  });

  const create = async (e) => {
    e.preventDefault();
    setBusy(true);
    setCreateMsg(null);
    const res = await createRole({
      name: form.name,
      department_id: form.department_id ? Number(form.department_id) : null,
      description: form.description || null,
    });
    setBusy(false);
    if (res.ok) {
      setCreateMsg({ ok: true, text: `${form.name} created. Select it to add permissions.` });
      setForm({ name: "", department_id: "", description: "" });
      reload();
      setSelected(res.data);
    } else setCreateMsg({ ok: false, text: res.error });
  };

  return (
    <Page
      title="Roles & access"
      subtitle="A role decides what its members can read, generate and manage."
      actions={
        <select className="pt-select compact" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="">All departments</option>
          {departments.map((d) => (
            <option key={d.id} value={d.key}>{d.display_name}</option>
          ))}
        </select>
      }
    >
      <Card title="Roles">
        <DataTable
          rows={roles}
          selectedId={selected?.id}
          onRowClick={(r) => {
            setSelected(r);
            setMsg(null);
          }}
          columns={[
            { key: "name", label: "Role", render: (r) => <strong>{r.name}</strong> },
            { key: "department", label: "Department", render: (r) => deptLabel(r.department) },
            {
              key: "permissions",
              label: "Can",
              render: (r) =>
                r.permissions?.length ? (
                  <span className="pt-pills">
                    {r.permissions.map((p) => (
                      <Pill key={p} tone="muted">{permLabel(p)}</Pill>
                    ))}
                  </span>
                ) : (
                  <span className="pt-muted pt-small">nothing yet</span>
                ),
            },
          ]}
        />
      </Card>

      <div className="pt-grid-2">
        <Card title={selected ? `${selected.name} · ${deptLabel(selected.department)}` : "Edit a role"}>
          {!selected ? (
            <EmptyState>Select a role above to change what it allows.</EmptyState>
          ) : (
            <>
              <h3>Allowed</h3>
              {selected.permissions?.length ? (
                <div className="pt-pills" style={{ marginBottom: "1rem" }}>
                  {selected.permissions.map((p) => (
                    <Pill key={p} tone="accent">
                      {permLabel(p)}
                      <button
                        title="Remove"
                        onClick={() => apply(() => revokePermission(selected.id, p), `Removed “${permLabel(p)}”.`)}
                      >
                        ×
                      </button>
                    </Pill>
                  ))}
                </div>
              ) : (
                <p className="pt-muted pt-small">This role has no permissions yet.</p>
              )}

              <h3>Add</h3>
              {scopesOrdered.length === 0 ? (
                <p className="pt-muted pt-small">Every permission is already granted.</p>
              ) : (
                scopesOrdered.map((scope) => (
                  <div key={scope} style={{ marginBottom: "0.6rem" }}>
                    <div className="pt-muted pt-small" style={{ marginBottom: "0.25rem" }}>
                      {scope === "admin" ? "Administration" : deptLabel(scope)}
                    </div>
                    <div className="pt-pills">
                      {grouped[scope].map((p) => (
                        <Pill key={p.key}>
                          {permLabel(p.key)}
                          <button
                            title={p.description || "Add"}
                            onClick={() => apply(() => grantPermissions(selected.id, [p.key]), `Added “${permLabel(p.key)}”.`)}
                          >
                            +
                          </button>
                        </Pill>
                      ))}
                    </div>
                  </div>
                ))
              )}

              <h3 style={{ marginTop: "1rem" }}>Apply a standard set</h3>
              <div className="pt-row">
                <select className="pt-select compact" value={tpl} onChange={(e) => setTpl(e.target.value)}>
                  {PERMISSION_TEMPLATES.map((t) => (
                    <option key={t} value={t}>{t.replace(/_/g, " ")}</option>
                  ))}
                </select>
                <button
                  className="pt-btn small"
                  onClick={() => apply(() => applyTemplate(selected.id, tpl), `Applied the “${tpl.replace(/_/g, " ")}” set.`)}
                >
                  Apply
                </button>
              </div>
              {msg ? <Alert tone={msg.ok ? "ok" : "err"}>{msg.text}</Alert> : null}
            </>
          )}
        </Card>

        <Card title="Create a role">
          <form onSubmit={create}>
            <Field label="Role name">
              <input className="pt-input" required placeholder="e.g. Analyst" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label="Department">
              <select className="pt-select" value={form.department_id} onChange={(e) => setForm({ ...form, department_id: e.target.value })}>
                <option value="">All departments (global role)</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>{d.display_name}</option>
                ))}
              </select>
            </Field>
            <Field label="Description">
              <input className="pt-input" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </Field>
            {createMsg ? <Alert tone={createMsg.ok ? "ok" : "err"}>{createMsg.text}</Alert> : null}
            <button className="pt-btn primary" disabled={busy}>
              {busy ? "Creating…" : "Create role"}
            </button>
          </form>
        </Card>
      </div>
    </Page>
  );
}
