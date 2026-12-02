import React from "react";
import { Link } from "react-router-dom";

export function Page({ title, subtitle, actions, crumbs, narrow, children }) {
  return (
    <div className={`pt-page${narrow ? " narrow" : ""}`}>
      {crumbs ? (
        <div className="pt-crumbs">
          {crumbs.map((c, i) => (
            <React.Fragment key={i}>
              {i > 0 ? " / " : null}
              {c.to ? <Link to={c.to}>{c.label}</Link> : <span>{c.label}</span>}
            </React.Fragment>
          ))}
        </div>
      ) : null}
      {title ? (
        <div className="pt-page-head">
          <div>
            <h1>{title}</h1>
            {subtitle ? <p>{subtitle}</p> : null}
          </div>
          {actions ? <div className="pt-row">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </div>
  );
}

export function Card({ title, actions, children, className = "" }) {
  return (
    <section className={`pt-card ${className}`}>
      {title || actions ? (
        <div className="pt-card-head">
          {title ? <h2>{title}</h2> : <span />}
          {actions ? <div className="pt-row">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

export function Pill({ tone = "", children }) {
  return <span className={`pt-pill ${tone}`}>{children}</span>;
}

export function StatusPill({ status }) {
  const tone =
    status === "completed"
      ? "ok"
      : status === "failed"
        ? "err"
        : status === "running"
          ? "warn"
          : "muted"; // queued, cancelled and anything unknown
  return <Pill tone={tone}>{status === "cancelled" ? "stopped" : status}</Pill>;
}

export function EmptyState({ title, children }) {
  return (
    <div className="pt-empty">
      {title ? <strong>{title}</strong> : null}
      {children}
    </div>
  );
}

export function Alert({ tone = "info", children }) {
  if (!children) return null;
  return <div className={`pt-alert ${tone}`}>{children}</div>;
}

export function Field({ label, children, inline }) {
  return (
    <label className={`pt-label${inline ? " inline" : ""}`}>
      {label}
      {children}
    </label>
  );
}

const KIND_LABEL = { pdf: "PDF", docx: "Word", xlsx: "Excel", text: "Text" };

/**
 * Downloadable file row. Props: kind (pdf|docx|xlsx), title, name, onDownload() -> Promise<{ok,error}>
 */
export function FileCard({ kind, title, name, onDownload, extra }) {
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState(null);
  const dl = async () => {
    setBusy(true);
    setErr(null);
    const res = await onDownload();
    if (res && !res.ok) setErr(res.error || "Download failed");
    setBusy(false);
  };
  return (
    <div className="pt-file">
      <div className={`pt-file-icon ${kind || ""}`}>{(kind || "file").toUpperCase()}</div>
      <div className="pt-file-body">
        <div className="pt-file-title">{title}</div>
        <div className="pt-file-name">{name}</div>
        {extra ? <div className="pt-small pt-muted">{extra}</div> : null}
        {err ? <div className="pt-alert err">{err}</div> : null}
      </div>
      <button className="pt-btn" onClick={dl} disabled={busy}>
        {busy ? "Downloading…" : `Download ${KIND_LABEL[kind] || ""}`}
      </button>
    </div>
  );
}

/**
 * Simple table. columns: [{ key, label, render?(row) }], rows: [], onRowClick?(row), selectedId?
 */
export function DataTable({ columns, rows, rowKey = "id", onRowClick, selectedId, empty = "Nothing to show yet." }) {
  if (!rows?.length) return <EmptyState>{empty}</EmptyState>;
  return (
    <table className="pt-table">
      <thead>
        <tr>
          {columns.map((c) => (
            <th key={c.key}>{c.label}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr
            key={r[rowKey]}
            className={`${onRowClick ? "clickable" : ""}${selectedId === r[rowKey] ? " selected" : ""}`}
            onClick={onRowClick ? () => onRowClick(r) : undefined}
          >
            {columns.map((c) => (
              <td key={c.key}>{c.render ? c.render(r) : r[c.key]}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* ---------- minimal markdown renderer (headings, lists, tables, emphasis, code) ---------- */

function inline(text) {
  const parts = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*|_[^_]+_)/g;
  let last = 0;
  let m;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const tok = m[0];
    if (tok.startsWith("**")) parts.push(<strong key={m.index}>{tok.slice(2, -2)}</strong>);
    else if (tok.startsWith("`")) parts.push(<code key={m.index}>{tok.slice(1, -1)}</code>);
    else parts.push(<em key={m.index}>{tok.slice(1, -1)}</em>);
    last = m.index + tok.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

export function Markdown({ source }) {
  const lines = (source || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0;
  let key = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h) {
      const Tag = `h${h[1].length}`;
      out.push(<Tag key={key++}>{inline(h[2])}</Tag>);
      i++;
      continue;
    }
    if (/^(-{3,}|\*{3,})$/.test(line.trim())) {
      out.push(<hr key={key++} />);
      i++;
      continue;
    }
    if (line.startsWith("```")) {
      const buf = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i++]);
      i++;
      out.push(
        <pre key={key++}>
          <code>{buf.join("\n")}</code>
        </pre>,
      );
      continue;
    }
    if (line.trim().startsWith("|")) {
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(lines[i++]);
      const cells = (r) =>
        r
          .trim()
          .replace(/^\||\|$/g, "")
          .split("|")
          .map((c) => c.trim());
      const header = cells(rows[0]);
      const body = rows.slice(1).filter((r) => !/^\|?\s*:?-{2,}/.test(r.trim()));
      out.push(
        <table key={key++}>
          <thead>
            <tr>
              {header.map((c, j) => (
                <th key={j}>{inline(c)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {body.map((r, ri) => (
              <tr key={ri}>
                {cells(r).map((c, j) => (
                  <td key={j}>{inline(c)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>,
      );
      continue;
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*([-*]|\d+\.)\s+/, ""));
        i++;
      }
      const Tag = ordered ? "ol" : "ul";
      out.push(
        <Tag key={key++}>
          {items.map((it, j) => (
            <li key={j}>{inline(it)}</li>
          ))}
        </Tag>,
      );
      continue;
    }
    if (line.startsWith(">")) {
      const buf = [];
      while (i < lines.length && lines[i].startsWith(">")) buf.push(lines[i++].replace(/^>\s?/, ""));
      out.push(<blockquote key={key++}>{inline(buf.join(" "))}</blockquote>);
      continue;
    }
    const buf = [];
    while (i < lines.length && lines[i].trim() && !/^(#|\||>|```|\s*([-*]|\d+\.)\s)/.test(lines[i])) {
      buf.push(lines[i++]);
    }
    out.push(<p key={key++}>{inline(buf.join(" "))}</p>);
  }
  return <div className="pt-md">{out}</div>;
}
