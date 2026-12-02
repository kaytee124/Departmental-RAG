import React from "react";
import { createUser, listDepartments, listRoles, updateUser } from "../api/endpoints.js";
import { Endpoint, Field, JsonPanel, useAsync } from "../components/ui.jsx";

export default function AdminUsersPage() {
  const [departments, setDepartments] = React.useState([]);
  const [roles, setRoles] = React.useState([]);
  const lookups = useAsync();

  const [form, setForm] = React.useState({
    email: "hr.user@example.com",
    full_name: "HR User",
    password: "Password123!",
    department_id: "",
    role_id: "",
  });
  const create = useAsync();

  const [patch, setPatch] = React.useState({
    user_id: "",
    is_active: "",
    role_id: "",
    department_id: "",
  });
  const update = useAsync();

  const loadLookups = React.useCallback(async () => {
    const res = await lookups.run(async () => {
      const [d, r] = await Promise.all([listDepartments(), listRoles()]);
      if (d.ok) setDepartments(d.data);
      if (r.ok) setRoles(r.data);
      return d.ok ? r : d;
    });
    return res;
  }, [lookups]);

  React.useEffect(() => {
    loadLookups();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const rolesForDept = roles.filter(
    (r) => !form.department_id || String(r.department_id) === String(form.department_id),
  );

  const submitCreate = async (e) => {
    e.preventDefault();
    await create.run(() =>
      createUser({
        email: form.email,
        full_name: form.full_name,
        password: form.password,
        department_id: Number(form.department_id),
        role_id: Number(form.role_id),
      }),
    );
  };

  const submitPatch = async (e) => {
    e.preventDefault();
    const body = {};
    if (patch.is_active !== "") body.is_active = patch.is_active === "true";
    if (patch.role_id !== "") body.role_id = Number(patch.role_id);
    if (patch.department_id !== "") body.department_id = Number(patch.department_id);
    await update.run(() => updateUser(patch.user_id, body));
  };

  return (
    <div>
      <div className="page-head">
        <h2>Admin · Users</h2>
        <p>
          Requires <span className="inline-code">admin.users.create</span>. No list endpoint
          exists; note the <span className="inline-code">id</span> from create responses.
        </p>
      </div>
      <div className="card">
        <div className="row">
          <button className="btn secondary" onClick={loadLookups} disabled={lookups.busy}>
            Reload departments & roles
          </button>
          <span className="note">
            {departments.length} departments, {roles.length} roles loaded
          </span>
        </div>
        {lookups.result && !lookups.result.ok ? <JsonPanel result={lookups.result} /> : null}
      </div>
      <div className="grid-2">
        <div className="card">
          <h2>
            Create user <Endpoint method="POST" path="/auth/admin/users" />
          </h2>
          <form onSubmit={submitCreate}>
            <Field label="Email">
              <input
                type="email"
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
              />
            </Field>
            <Field label="Full name">
              <input
                value={form.full_name}
                onChange={(e) => setForm({ ...form, full_name: e.target.value })}
              />
            </Field>
            <Field label="Password (min 8)">
              <input
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
              />
            </Field>
            <Field label="Department">
              <select
                value={form.department_id}
                onChange={(e) => setForm({ ...form, department_id: e.target.value, role_id: "" })}
              >
                <option value="">— select —</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.key} (#{d.id}){d.is_active ? "" : " [inactive]"}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Role (must belong to the department)">
              <select
                value={form.role_id}
                onChange={(e) => setForm({ ...form, role_id: e.target.value })}
              >
                <option value="">— select —</option>
                {rolesForDept.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} — {r.department ?? "global"} (#{r.id})
                  </option>
                ))}
              </select>
            </Field>
            <button className="btn" disabled={create.busy || !form.department_id || !form.role_id}>
              Create
            </button>
          </form>
          <JsonPanel result={create.result} />
        </div>
        <div className="card">
          <h2>
            Update user <Endpoint method="PATCH" path="/auth/admin/users/{user_id}" />
          </h2>
          <form onSubmit={submitPatch}>
            <Field label="User id">
              <input
                value={patch.user_id}
                onChange={(e) => setPatch({ ...patch, user_id: e.target.value })}
              />
            </Field>
            <Field label="is_active">
              <select
                value={patch.is_active}
                onChange={(e) => setPatch({ ...patch, is_active: e.target.value })}
              >
                <option value="">(unchanged)</option>
                <option value="true">true</option>
                <option value="false">false (deactivate — live tokens stop working)</option>
              </select>
            </Field>
            <Field label="role_id">
              <select
                value={patch.role_id}
                onChange={(e) => setPatch({ ...patch, role_id: e.target.value })}
              >
                <option value="">(unchanged)</option>
                {roles.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} — {r.department ?? "global"} (#{r.id})
                  </option>
                ))}
              </select>
            </Field>
            <Field label="department_id">
              <select
                value={patch.department_id}
                onChange={(e) => setPatch({ ...patch, department_id: e.target.value })}
              >
                <option value="">(unchanged)</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.key} (#{d.id})
                  </option>
                ))}
              </select>
            </Field>
            <button className="btn" disabled={update.busy || !patch.user_id}>
              Patch
            </button>
          </form>
          <JsonPanel result={update.result} />
        </div>
      </div>
    </div>
  );
}
