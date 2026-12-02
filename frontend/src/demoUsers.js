/**
 * Demo accounts shared by the Login quick-fill, the "Seed demo users" button and
 * tools/seed-demo-users.mjs. Plain ESM with no Vite-specific imports so Node can load it.
 */
export const ADMIN_LOGIN = { email: "admin@example.com", password: "ChangeMeAdmin123!" };

export const DEMO_PASSWORD = "Password123!";

/** department key + seeded role name -> user */
export const DEMO_USERS = [
  { label: "HR user", email: "hr.user@example.com", full_name: "HR User", department: "hr", role: "User" },
  {
    label: "Finance manager",
    email: "fin.manager@example.com",
    full_name: "Finance Manager",
    department: "finance",
    role: "Manager",
  },
  {
    label: "Finance user",
    email: "fin.user@example.com",
    full_name: "Finance User",
    department: "finance",
    role: "User",
  },
  {
    label: "RA manager",
    email: "ra.manager@example.com",
    full_name: "RA Manager",
    department: "revenue_assurance",
    role: "Manager",
  },
  {
    label: "RA user",
    email: "ra.user@example.com",
    full_name: "RA User",
    department: "revenue_assurance",
    role: "User",
  },
  { label: "BD user", email: "bd.user@example.com", full_name: "BD User", department: "bd", role: "User" },
  {
    label: "Compliance user",
    email: "compliance.user@example.com",
    full_name: "Compliance User",
    department: "compliance",
    role: "User",
  },
  {
    label: "Audit user",
    email: "audit.user@example.com",
    full_name: "Audit User",
    department: "audit",
    role: "User",
  },
];

/**
 * Resolve department_id / role_id for each demo user and create any that are missing.
 * `api` is an object with async `listDepartments()`, `listRoles()`, `createUser(body)` that
 * return `{ ok, status, data, error }`. Returns a per-user result list.
 */
export async function seedDemoUsers(api, users = DEMO_USERS) {
  const [deps, roles] = await Promise.all([api.listDepartments(), api.listRoles()]);
  if (!deps.ok) return [{ email: "*", status: "error", detail: `departments: ${deps.error}` }];
  if (!roles.ok) return [{ email: "*", status: "error", detail: `roles: ${roles.error}` }];

  const results = [];
  for (const u of users) {
    const dept = deps.data.find((d) => d.key === u.department);
    const role = roles.data.find((r) => r.department === u.department && r.name === u.role);
    if (!dept || !role) {
      results.push({
        email: u.email,
        status: "skipped",
        detail: `no ${!dept ? "department" : "role"} for ${u.department}/${u.role}`,
      });
      continue;
    }
    const res = await api.createUser({
      email: u.email,
      full_name: u.full_name,
      password: DEMO_PASSWORD,
      department_id: dept.id,
      role_id: role.id,
    });
    if (res.ok) {
      results.push({ email: u.email, status: "created", detail: `id=${res.data.id}` });
    } else if (res.status === 409) {
      results.push({ email: u.email, status: "exists", detail: res.error });
    } else {
      results.push({ email: u.email, status: "error", detail: `${res.status} ${res.error}` });
    }
  }
  return results;
}
