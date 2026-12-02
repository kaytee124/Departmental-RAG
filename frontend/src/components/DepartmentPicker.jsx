import React from "react";
import { SEED_DEPARTMENTS } from "../api/endpoints.js";
import { Field } from "./ui.jsx";

/**
 * Department picker: defaults to the logged-in user's department, lets you type any key
 * (useful for testing 403 department-mismatch and 404 unknown-department paths).
 */
export default function DepartmentPicker({ auth, value, onChange, label = "Department" }) {
  const mine = auth?.identity?.department;
  const options = Array.from(new Set([mine, ...SEED_DEPARTMENTS].filter(Boolean)));
  return (
    <Field
      label={label}
      hint={
        mine
          ? `Your token department is "${mine}". Other values should return 403.`
          : "Superadmin has no department — department routes return 403."
      }
    >
      <input list="dept-options" value={value} onChange={(e) => onChange(e.target.value)} />
      <datalist id="dept-options">
        {options.map((d) => (
          <option key={d} value={d} />
        ))}
      </datalist>
    </Field>
  );
}
