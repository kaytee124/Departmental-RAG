import React from "react";
import { createDepartment, listDepartments, updateDepartment } from "../../../api/endpoints.js";
import { Alert, Card, DataTable, EmptyState, Field, Page, Pill } from "../../components.jsx";

export default function DepartmentsPage() {
  const [departments, setDepartments] = React.useState([]);
  const [err, setErr] = React.useState(null);
  const [selected, setSelected] = React.useState(null);
  const [edit, setEdit] = React.useState({});
  const [editMsg, setEditMsg] = React.useState(null);
  const [form, setForm] = React.useState({ key: "", display_name: "", description: "", rag_enabled: true });
  const [createMsg, setCreateMsg] = React.useState(null);
  const [busy, setBusy] = React.useState(false);

  const reload = React.useCallback(async () => {
    const res = await listDepartments();
    if (res.ok) setDepartments(res.data);
    else setErr(res.error);
  }, []);
  React.useEffect(() => {
    reload();
  }, [reload]);

  const select = (d) => {
    setSelected(d);
    setEdit({ display_name: d.display_name, description: d.description || "", is_active: d.is_active, rag_enabled: d.rag_enabled });
    setEditMsg(null);
  };

  const save = async (e) => {
    e.preventDefault();
    const body = {};
    if (edit.display_name !== selected.display_name) body.display_name = edit.display_name;
    if ((edit.description || "") !== (selected.description || "")) body.description = edit.description;
    if (edit.is_active !== selected.is_active) body.is_active = edit.is_active;
    if (edit.rag_enabled !== selected.rag_enabled) body.rag_enabled = edit.rag_enabled;
    if (!Object.keys(body).length) return setEditMsg({ ok: true, text: "No changes to save." });
    const res = await updateDepartment(selected.id, body);
    if (res.ok) {
      setEditMsg({ ok: true, text: "Saved." });
      setSelected(res.data);
      reload();
    } else setEditMsg({ ok: false, text: res.error });
  };

  const create = async (e) => {
    e.preventDefault();
    setBusy(true);
    setCreateMsg(null);
    const res = await createDepartment({
      key: form.key,
      display_name: form.display_name,
      description: form.description || null,
      rag_enabled: form.rag_enabled,
    });
    setBusy(false);
    if (res.ok) {
      setCreateMsg({ ok: true, text: `${form.display_name} created with User and Manager roles.` });
      setForm({ key: "", display_name: "", description: "", rag_enabled: true });
      reload();
    } else {
      setCreateMsg({ ok: false, text: res.status === 409 ? "That department key is already in use." : res.error });
    }
  };

  const suggestKey = (name) =>
    name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^[^a-z]+/, "");

  return (
    <Page title="Departments" subtitle="Each department has its own document library, roles and assistant.">
      {err ? <Alert tone="err">{err}</Alert> : null}
      <Card title="All departments">
        <DataTable
          rows={departments}
          selectedId={selected?.id}
          onRowClick={select}
          columns={[
            { key: "display_name", label: "Department", render: (d) => <strong>{d.display_name}</strong> },
            { key: "description", label: "Description", render: (d) => <span className="pt-muted">{d.description}</span> },
            {
              key: "state",
              label: "Status",
              render: (d) => (
                <span className="pt-pills">
                  {d.is_active ? <Pill tone="ok">active</Pill> : <Pill tone="err">inactive</Pill>}
                  {d.rag_enabled ? <Pill tone="accent">assistant on</Pill> : <Pill tone="muted">assistant off</Pill>}
                </span>
              ),
            },
            { key: "edit", label: "", render: () => <span className="pt-link small">edit</span> },
          ]}
        />
      </Card>

      <div className="pt-grid-2">
        <Card title={selected ? `Edit ${selected.display_name}` : "Edit a department"}>
          {!selected ? (
            <EmptyState>Select a department above to rename it, change its description or switch the assistant on or off.</EmptyState>
          ) : (
            <form onSubmit={save}>
              <Field label="Display name">
                <input className="pt-input" value={edit.display_name} onChange={(e) => setEdit({ ...edit, display_name: e.target.value })} />
              </Field>
              <Field label="Description">
                <input className="pt-input" value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} />
              </Field>
              <label className="pt-check">
                <input type="checkbox" checked={!!edit.rag_enabled} onChange={(e) => setEdit({ ...edit, rag_enabled: e.target.checked })} />
                Assistant enabled for this department
              </label>
              <label className="pt-check">
                <input type="checkbox" checked={!!edit.is_active} onChange={(e) => setEdit({ ...edit, is_active: e.target.checked })} />
                Department is active (staff can sign in)
              </label>
              {editMsg ? <Alert tone={editMsg.ok ? "ok" : "err"}>{editMsg.text}</Alert> : null}
              <div className="pt-row">
                <button className="pt-btn primary">Save changes</button>
                <button type="button" className="pt-btn" onClick={() => setSelected(null)}>Cancel</button>
              </div>
            </form>
          )}
        </Card>

        <Card title="Create a department">
          <form onSubmit={create}>
            <Field label="Display name">
              <input
                className="pt-input"
                required
                placeholder="e.g. Legal Affairs"
                value={form.display_name}
                onChange={(e) => setForm({ ...form, display_name: e.target.value, key: form.keyTouched ? form.key : suggestKey(e.target.value) })}
              />
            </Field>
            <Field label="Short key (lowercase, used internally)">
              <input
                className="pt-input"
                required
                pattern="[a-z][a-z0-9_]*"
                placeholder="e.g. legal"
                value={form.key}
                onChange={(e) => setForm({ ...form, key: e.target.value, keyTouched: true })}
              />
            </Field>
            <Field label="Description">
              <input className="pt-input" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </Field>
            <label className="pt-check">
              <input type="checkbox" checked={form.rag_enabled} onChange={(e) => setForm({ ...form, rag_enabled: e.target.checked })} />
              Enable the assistant for this department
            </label>
            {createMsg ? <Alert tone={createMsg.ok ? "ok" : "err"}>{createMsg.text}</Alert> : null}
            <button className="pt-btn primary" disabled={busy}>
              {busy ? "Creating…" : "Create department"}
            </button>
            <p className="pt-muted pt-small">
              A new department gets a User role, a Manager role and an empty document library.
            </p>
          </form>
        </Card>
      </div>
    </Page>
  );
}
