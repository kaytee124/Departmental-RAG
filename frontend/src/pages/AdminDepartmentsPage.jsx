import React from "react";
import { createDepartment, listDepartments, updateDepartment } from "../api/endpoints.js";
import { Endpoint, Field, JsonPanel, useAsync } from "../components/ui.jsx";

export default function AdminDepartmentsPage() {
  const list = useAsync();
  const create = useAsync();
  const update = useAsync();
  const [selected, setSelected] = React.useState(null);

  const [form, setForm] = React.useState({
    key: "legal",
    display_name: "Legal Affairs",
    description: "",
    rag_enabled: true,
  });
  const [patch, setPatch] = React.useState({
    display_name: "",
    description: "",
    is_active: "",
    rag_enabled: "",
  });

  const reload = React.useCallback(() => list.run(listDepartments), [list]);
  React.useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const submitCreate = async (e) => {
    e.preventDefault();
    const res = await create.run(() =>
      createDepartment({
        key: form.key,
        display_name: form.display_name,
        description: form.description || null,
        rag_enabled: form.rag_enabled,
      }),
    );
    if (res.ok) reload();
  };

  const submitPatch = async (e) => {
    e.preventDefault();
    const body = {};
    if (patch.display_name) body.display_name = patch.display_name;
    if (patch.description) body.description = patch.description;
    if (patch.is_active !== "") body.is_active = patch.is_active === "true";
    if (patch.rag_enabled !== "") body.rag_enabled = patch.rag_enabled === "true";
    const res = await update.run(() => updateDepartment(selected.id, body));
    if (res.ok) reload();
  };

  const departments = list.result?.ok ? list.result.data : [];

  return (
    <div>
      <div className="page-head">
        <h2>Admin · Departments</h2>
        <p>
          Requires <span className="inline-code">admin.departments.manage</span>. Creating a
          department seeds <span className="inline-code">{"{key}.read/.write"}</span>, User/Manager
          roles, and Knowledge folders.
        </p>
      </div>
      <div className="card">
        <h2>
          Departments <Endpoint method="GET" path="/auth/admin/departments" />
          <button className="btn small secondary" onClick={reload} disabled={list.busy}>
            Reload
          </button>
        </h2>
        <table className="data">
          <thead>
            <tr>
              <th>id</th>
              <th>key</th>
              <th>display_name</th>
              <th>active</th>
              <th>rag_enabled</th>
              <th>description</th>
            </tr>
          </thead>
          <tbody>
            {departments.map((d) => (
              <tr
                key={d.id}
                className={`selectable${selected?.id === d.id ? " selected" : ""}`}
                onClick={() => setSelected(d)}
              >
                <td>{d.id}</td>
                <td>{d.key}</td>
                <td>{d.display_name}</td>
                <td>{String(d.is_active)}</td>
                <td>{String(d.rag_enabled)}</td>
                <td>{d.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!list.result?.ok ? <JsonPanel result={list.result} /> : null}
      </div>
      <div className="grid-2">
        <div className="card">
          <h2>
            Create <Endpoint method="POST" path="/auth/admin/departments" />
          </h2>
          <form onSubmit={submitCreate}>
            <Field label="key (lowercase, letters/digits/_ , starts with a letter)">
              <input value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
            </Field>
            <Field label="display_name">
              <input
                value={form.display_name}
                onChange={(e) => setForm({ ...form, display_name: e.target.value })}
              />
            </Field>
            <Field label="description">
              <input
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
              />
            </Field>
            <Field label="rag_enabled">
              <input
                type="checkbox"
                checked={form.rag_enabled}
                onChange={(e) => setForm({ ...form, rag_enabled: e.target.checked })}
              />
            </Field>
            <button className="btn" disabled={create.busy}>
              Create
            </button>
          </form>
          <JsonPanel result={create.result} />
        </div>
        <div className="card">
          <h2>
            Update <Endpoint method="PATCH" path="/auth/admin/departments/{id}" />
          </h2>
          {selected ? (
            <form onSubmit={submitPatch}>
              <p className="note">
                Selected: <strong>{selected.key}</strong> (#{selected.id})
              </p>
              <Field label="display_name (blank = unchanged)">
                <input
                  value={patch.display_name}
                  onChange={(e) => setPatch({ ...patch, display_name: e.target.value })}
                />
              </Field>
              <Field label="description (blank = unchanged)">
                <input
                  value={patch.description}
                  onChange={(e) => setPatch({ ...patch, description: e.target.value })}
                />
              </Field>
              <Field label="is_active">
                <select
                  value={patch.is_active}
                  onChange={(e) => setPatch({ ...patch, is_active: e.target.value })}
                >
                  <option value="">(unchanged)</option>
                  <option value="true">true</option>
                  <option value="false">false (soft-deactivate)</option>
                </select>
              </Field>
              <Field label="rag_enabled">
                <select
                  value={patch.rag_enabled}
                  onChange={(e) => setPatch({ ...patch, rag_enabled: e.target.value })}
                >
                  <option value="">(unchanged)</option>
                  <option value="true">true</option>
                  <option value="false">false</option>
                </select>
              </Field>
              <button className="btn" disabled={update.busy}>
                Patch
              </button>
            </form>
          ) : (
            <p className="note">Click a row above to select a department.</p>
          )}
          <JsonPanel result={update.result} />
        </div>
      </div>
    </div>
  );
}
