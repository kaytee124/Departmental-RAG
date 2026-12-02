export const BRAND = {
  name: "Emergent AI",
  tagline: "Emergent Payments internal assistant",
  mark: "E",
  company: "Emergent Payments",
};

export const DEPARTMENT_LABELS = {
  finance: "Finance",
  revenue_assurance: "Revenue Assurance",
  hr: "Human Resources",
  bd: "Business Development",
  compliance: "Compliance",
  audit: "Internal Audit",
};

export function departmentLabel(key) {
  if (!key) return "Administration";
  return DEPARTMENT_LABELS[key] || key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Identity `user` is normally the full name; fall back to deriving one from an email. */
export function displayName(user) {
  if (!user) return "there";
  if (!user.includes("@")) return user;
  return user
    .split("@")[0]
    .split(/[._-]+/)
    .filter(Boolean)
    .map((p) => p.charAt(0).toUpperCase() + p.slice(1))
    .join(" ");
}

/** First name for greetings; keeps short all-caps tokens like "RA" attached ("RA Manager"). */
export function firstName(user) {
  const name = displayName(user);
  const parts = name.split(" ");
  if (parts.length > 1 && /^[A-Z]{1,3}$/.test(parts[0])) return name;
  return parts[0];
}

export function initials(email) {
  const name = displayName(email);
  return name
    .split(" ")
    .slice(0, 2)
    .map((p) => p[0])
    .join("")
    .toUpperCase();
}

/** "knowledge/hr/leave_policy.md" -> "Leave Policy" */
export function prettySource(src) {
  if (!src) return "document";
  const base = String(src).split(/[\\/]/).pop();
  return base
    .replace(/\.[^.]+$/, "")
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Strip markdown markers from a retrieved passage so it reads as prose. */
export function cleanSnippet(text) {
  if (!text) return "";
  let s = String(text)
    .replace(/(^|\s)#{1,6}\s+/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*\*/g, "")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^\s*[-*]\s+/gm, "")
    .replace(/\|/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim();
  // Chunks often start mid-sentence; begin at the first sentence boundary if one is near the start.
  if (/^[a-z)]/.test(s)) {
    const m = /[.!?:]\s+(?=[A-Z0-9])/.exec(s.slice(0, 120));
    if (m) s = s.slice(m.index + m[0].length);
  }
  // ...and often end mid-word; cut back to the last sentence boundary when one is near the end.
  if (!/[.!?]$/.test(s)) {
    const idx = Math.max(s.lastIndexOf(". "), s.lastIndexOf("? "), s.lastIndexOf("! "));
    if (idx > s.length - 120 && idx > 40) s = s.slice(0, idx + 1);
    else s = `${s.replace(/\s+\S*$/, "")}…`;
  }
  return s;
}

export function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export function formatDateTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}
