import React from "react";
import { createUser, listDepartments, listRoles, updateUser } from "../../../api/endpoints.js";
import { useAuth } from "../../auth.jsx";
import { Alert, Card, DataTable, EmptyState, Field, Page, Pill } from "../../components.jsx";

const KEY = "ep-ai-admin-users";

function loadCreated() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

export default function UsersPage() {
  useAuth();
  const [departments, setDepartments] = React.useState([]);
  const [roles, setRoles] = React.useState([]);
  const [created, setCreated] = React.useState(loadCreated);
  const [form, setForm] = React.useState({ email: "", full_name: "", password: "", department_id: "", role_id: "" });
  const [busy, setBusy] = React.useState(false);
  const [msg, setMsg] = React.useState(null);
  const [editing, setEditing] = React.useState(null);
  const [edit, setEdit] = React.useState({ is_active: "", role_id: "", department_id: "" });
  const [editMsg, setEditMsg] = React.useState(null);

  React.useEffect(() => {
    Promise.all([listDepartments(), listRoles()]).then(([d, r]) => {
      if (d.ok) setDepartments(d.data);
      if (r.ok) setRoles(r.data);
    });
  }, []);

  React.useEffect(() => localStorage.setItem(KEY, JSON.stringify(created)), [created]);

  const deptName = (id) => departments.find((d) => d.id === id)?.display_name || `#${id}`;
  const roleName = (id) => roles.find((r) => r.id === id)?.name || `#${id}`;
  const rolesFor = (deptId) => roles.filter((r) => String(r.department_id) === String(deptId));

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    const res = await createUser({
      email: form.email,
      full_name: form.full_name,
      password: form.password,
      department_id: Number(form.department_id),
      role_id: Number(form.role_id),
    });
    setBusy(false);
    if (res.ok) {
      const u = res.data;
      setCreated((list) => [
        {
          id: u.id,
          email: u.email || form.email,
          full_name: u.full_name || form.full_name,
          department_id: u.department_id ?? Number(form.department_id),
          role_id: u.role_id ?? Number(form.role_id),
          is_active: u.is_active ?? true,
          created_at: new Date().toISOString(),
        },
        ...list.filter((x) => x.id !== u.id),
      ]);
      setMsg({ ok: true, text: `${form.email} can now sign in.` });
      setForm({ email: "", full_name: "", password: "", department_id: "", role_id: "" });
    } else {
      setMsg({
        ok: false,
        text: res.status === 409 ? "A user with that email already exists." : res.error,
      });
    }
  };

  const startEdit = (u) => {
    setEditing(u);
    setEdit({ is_active: String(u.is_active), role_id: String(u.role_id), department_id: String(u.department_id) });
    setEditMsg(null);
  };

  const saveEdit = async (e) => {
    e.preventDefault();
    const body = {};
    if (edit.is_active !== String(editing.is_active)) body.is_active = edit.is_active === "true";
    if (edit.role_id !== String(editing.role_id)) body.role_id = Number(edit.role_id);
    if (edit.department_id !== String(editing.department_id)) body.department_id = Number(edit.department_id);
    if (!Object.keys(body).length) {
      setEditMsg({ ok: true, text: "No changes to save." });
      return;
    }
    const res = await updateUser(editing.id, body);
    if (res.ok) {
      setCreated((list) => list.map((u) => (u.id === editing.id ? { ...u, ...body } : u)));
      setEditMsg({ ok: true, text: "Saved." });
      setEditing(null);
    } else {
      setEditMsg({ ok: false, text: res.error });
    }
  };

  return (
    <Page title="Users" subtitle="Add staff accounts and control which department and role they belong to.">
      <div className="pt-grid-2">
        <Card title="Add a user">
          <form onSubmit={submit}>
            <Field label="Full name">
              <input className="pt-input" required value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
            </Field>
            <Field label="Work email">
              <input className="pt-input" type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </Field>
            <Field label="Temporary password (at least 8 characters)">
              <input className="pt-input" type="text" required minLength={8} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            </Field>
            <Field label="Department">
              <select className="pt-select" required value={form.department_id} onChange={(e) => setForm({ ...form, department_id: e.target.value, role_id: "" })}>
                <option value="">Select a department</option>
                {departments.filter((d) => d.is_active).map((d) => (
                  <option key={d.id} value={d.id}>{d.display_name}</option>
                ))}
              </select>
            </Field>
            <Field label="Role">
              <select className="pt-select" required value={form.role_id} disabled={!form.department_id} onChange={(e) => setForm({ ...form, role_id: e.target.value })}>
                <option value="">{form.department_id ? "Select a role" : "Choose a department first"}</option>
                {rolesFor(form.department_id).map((r) => (
                  <option key={r.id} value={r.id}>{r.name}</option>
                ))}
              </select>
            </Field>
            {msg ? <Alert tone={msg.ok ? "ok" : "err"}>{msg.text}</Alert> : null}
            <button className="pt-btn primary" disabled={busy}>
              {busy ? "Creating…" : "Create user"}
            </button>
          </form>
        </Card>

        <Card title={editing ? `Edit ${editing.full_name || editing.email}` : "Edit a user"}>
          {!editing ? (
            <EmptyState>Select a user from the list below to change their department, role or access.</EmptyState>
          ) : (
            <form onSubmit={saveEdit}>
              <p className="pt-muted pt-small" style={{ marginTop: 0 }}>{editing.email}</p>
              <Field label="Department">
                <select className="pt-select" value={edit.department_id} onChange={(e) => setEdit({ ...edit, department_id: e.target.value })}>
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>{d.display_name}</option>
                  ))}
                </select>
              </Field>
              <Field label="Role">
                <select className="pt-select" value={edit.role_id} onChange={(e) => setEdit({ ...edit, role_id: e.target.value })}>
                  {rolesFor(edit.department_id).map((r) => (
                    <option key={r.id} value={r.id}>{r.name}</option>
                  ))}
                </select>
              </Field>
              <Field label="Access">
                <select className="pt-select" value={edit.is_active} onChange={(e) => setEdit({ ...edit, is_active: e.target.value })}>
                  <option value="true">Active — can sign in</option>
                  <option value="false">Suspended — cannot sign in</option>
                </select>
              </Field>
              {editMsg ? <Alert tone={editMsg.ok ? "ok" : "err"}>{editMsg.text}</Alert> : null}
              <div className="pt-row">
                <button className="pt-btn primary">Save changes</button>
                <button type="button" className="pt-btn" onClick={() => setEditing(null)}>Cancel</button>
              </div>
            </form>
          )}
        </Card>
      </div>

      <Card title="Users added from this workstation">
        <DataTable
          rows={created}
          empty="Users you create will be listed here."
          selectedId={editing?.id}
          onRowClick={startEdit}
          columns={[
            { key: "full_name", label: "Name", render: (u) => <strong>{u.full_name}</strong> },
            { key: "email", label: "Email" },
            { key: "department_id", label: "Department", render: (u) => deptName(u.department_id) },
            { key: "role_id", label: "Role", render: (u) => roleName(u.role_id) },
            { key: "is_active", label: "Access", render: (u) => (u.is_active ? <Pill tone="ok">active</Pill> : <Pill tone="err">suspended</Pill>) },
            { key: "edit", label: "", render: () => <span className="pt-link small">edit</span> },
          ]}
        />
      </Card>
    </Page>
  );
}
