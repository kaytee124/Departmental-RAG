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
} from "../api/endpoints.js";
import { Chips, Endpoint, Field, JsonPanel, useAsync } from "../components/ui.jsx";

export default function AdminRbacPage() {
  const roles = useAsync();
  const perms = useAsync();
  const depts = useAsync();
  const create = useAsync();
  const grant = useAsync();
  const revoke = useAsync();
  const template = useAsync();

  const [deptFilter, setDeptFilter] = React.useState("");
  const [selectedRole, setSelectedRole] = React.useState(null);
  const [roleForm, setRoleForm] = React.useState({
    name: "Analyst",
    department_id: "",
    description: "",
  });
  const [grantKeys, setGrantKeys] = React.useState([]);
  const [revokeKey, setRevokeKey] = React.useState("");
  const [tpl, setTpl] = React.useState(PERMISSION_TEMPLATES[0]);

  const reloadRoles = React.useCallback(
    () => roles.run(() => listRoles(deptFilter || undefined)),
    [roles, deptFilter],
  );

  React.useEffect(() => {
    reloadRoles();
    perms.run(listPermissions);
    depts.run(listDepartments);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  React.useEffect(() => {
    reloadRoles();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deptFilter]);

  const roleList = roles.result?.ok ? roles.result.data : [];
  const permList = perms.result?.ok ? perms.result.data : [];
  const deptList = depts.result?.ok ? depts.result.data : [];

  const afterRoleChange = (res) => {
    if (res.ok) {
      setSelectedRole(res.data);
      reloadRoles();
    }
  };

  const submitRole = async (e) => {
    e.preventDefault();
    const res = await create.run(() =>
      createRole({
        name: roleForm.name,
        department_id: roleForm.department_id ? Number(roleForm.department_id) : null,
        description: roleForm.description || null,
      }),
    );
    afterRoleChange(res);
  };

  return (
    <div>
      <div className="page-head">
        <h2>Admin · Roles & permissions</h2>
        <p>
          Requires <span className="inline-code">admin.roles.manage</span>. Permission catalog is
          migration-seeded (no permission CRUD).
        </p>
      </div>

      <div className="card">
        <h2>
          Roles <Endpoint method="GET" path="/auth/admin/roles?department=" />
        </h2>
        <div className="row">
          <Field label="Filter by department key">
            <select value={deptFilter} onChange={(e) => setDeptFilter(e.target.value)}>
              <option value="">all</option>
              {deptList.map((d) => (
                <option key={d.id} value={d.key}>
                  {d.key}
                </option>
              ))}
            </select>
          </Field>
          <button className="btn secondary" onClick={reloadRoles} disabled={roles.busy}>
            Reload
          </button>
        </div>
        <table className="data">
          <thead>
            <tr>
              <th>id</th>
              <th>name</th>
              <th>department</th>
              <th>permissions</th>
            </tr>
          </thead>
          <tbody>
            {roleList.map((r) => (
              <tr
                key={r.id}
                className={`selectable${selectedRole?.id === r.id ? " selected" : ""}`}
                onClick={() => setSelectedRole(r)}
              >
                <td>{r.id}</td>
                <td>{r.name}</td>
                <td>{r.department ?? "global"}</td>
                <td>
                  <Chips items={r.permissions} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!roles.result?.ok ? <JsonPanel result={roles.result} /> : null}
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>
            Create role <Endpoint method="POST" path="/auth/admin/roles" />
          </h2>
          <form onSubmit={submitRole}>
            <Field label="name">
              <input
                value={roleForm.name}
                onChange={(e) => setRoleForm({ ...roleForm, name: e.target.value })}
              />
            </Field>
            <Field label="department (empty = global role)">
              <select
                value={roleForm.department_id}
                onChange={(e) => setRoleForm({ ...roleForm, department_id: e.target.value })}
              >
                <option value="">global</option>
                {deptList.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.key} (#{d.id})
                  </option>
                ))}
              </select>
            </Field>
            <Field label="description">
              <input
                value={roleForm.description}
                onChange={(e) => setRoleForm({ ...roleForm, description: e.target.value })}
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
            Permission catalog <Endpoint method="GET" path="/auth/admin/permissions" />
          </h2>
          <button className="btn small secondary" onClick={() => perms.run(listPermissions)}>
            Reload
          </button>
          <table className="data">
            <thead>
              <tr>
                <th>key</th>
                <th>description</th>
              </tr>
            </thead>
            <tbody>
              {permList.map((p) => (
                <tr key={p.id}>
                  <td>{p.key}</td>
                  <td>{p.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!perms.result?.ok ? <JsonPanel result={perms.result} /> : null}
        </div>
      </div>

      <div className="card">
        <h2>
          Selected role:{" "}
          {selectedRole ? `${selectedRole.name} (#${selectedRole.id})` : "click a role above"}
        </h2>
        {selectedRole ? (
          <div className="grid-2">
            <div>
              <h3>
                Grant <Endpoint method="POST" path="/auth/admin/roles/{id}/permissions" />
              </h3>
              <Field label="permission_keys (multi-select)">
                <select
                  multiple
                  size={8}
                  value={grantKeys}
                  onChange={(e) =>
                    setGrantKeys(Array.from(e.target.selectedOptions).map((o) => o.value))
                  }
                >
                  {permList.map((p) => (
                    <option key={p.key} value={p.key}>
                      {p.key}
                    </option>
                  ))}
                </select>
              </Field>
              <button
                className="btn"
                disabled={grant.busy || !grantKeys.length}
                onClick={async () =>
                  afterRoleChange(await grant.run(() => grantPermissions(selectedRole.id, grantKeys)))
                }
              >
                Grant
              </button>
              <JsonPanel result={grant.result} />

              <h3 style={{ marginTop: "1rem" }}>
                Apply template{" "}
                <Endpoint method="POST" path="/auth/admin/roles/{id}/apply-template" />
              </h3>
              <div className="row">
                <Field label="template">
                  <select value={tpl} onChange={(e) => setTpl(e.target.value)}>
                    {PERMISSION_TEMPLATES.map((t) => (
                      <option key={t}>{t}</option>
                    ))}
                  </select>
                </Field>
                <button
                  className="btn"
                  disabled={template.busy}
                  onClick={async () =>
                    afterRoleChange(await template.run(() => applyTemplate(selectedRole.id, tpl)))
                  }
                >
                  Apply
                </button>
              </div>
              <p className="note">409 if the template's department does not match the role's.</p>
              <JsonPanel result={template.result} />
            </div>
            <div>
              <h3>
                Revoke{" "}
                <Endpoint method="DELETE" path="/auth/admin/roles/{id}/permissions/{key}" />
              </h3>
              <Field label="permission key">
                <select value={revokeKey} onChange={(e) => setRevokeKey(e.target.value)}>
                  <option value="">— select —</option>
                  {(selectedRole.permissions || []).map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
              </Field>
              <button
                className="btn danger"
                disabled={revoke.busy || !revokeKey}
                onClick={async () =>
                  afterRoleChange(
                    await revoke.run(() => revokePermission(selectedRole.id, revokeKey)),
                  )
                }
              >
                Revoke
              </button>
              <JsonPanel result={revoke.result} />
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
