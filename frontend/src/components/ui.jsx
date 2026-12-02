import React from "react";

export function StatusBadge({ status }) {
  if (status === undefined || status === null) return null;
  let cls = "badge";
  if (status === 0) cls += " err";
  else if (status < 300) cls += " ok";
  else if (status < 500) cls += " warn";
  else cls += " err";
  return <span className={cls}>{status === 0 ? "NETWORK" : `HTTP ${status}`}</span>;
}

export function JsonPanel({ result, title = "Response" }) {
  if (!result) return null;
  return (
    <div className="json-panel">
      <div className="json-head">
        <span>{title}</span>
        <StatusBadge status={result.status} />
        {result.error ? <span className="note err">{result.error}</span> : null}
      </div>
      <pre>{JSON.stringify(result.data ?? null, null, 2)}</pre>
    </div>
  );
}

export function Field({ label, children, hint }) {
  return (
    <div className="field">
      <label>{label}</label>
      {children}
      {hint ? <span className="note">{hint}</span> : null}
    </div>
  );
}

export function Endpoint({ method, path }) {
  return (
    <span className="endpoint">
      {method} {path}
    </span>
  );
}

export function Chips({ items }) {
  if (!items || !items.length) return <span className="note">none</span>;
  return (
    <div className="chips">
      {items.map((item) => (
        <span className="chip" key={item}>
          {item}
        </span>
      ))}
    </div>
  );
}

/**
 * Renders an AskArtifactOut / ChatArtifactOut with a download button.
 * `onDownload(artifact)` must return an apiFetch-like result.
 */
export function ArtifactCard({ artifact, onDownload, label = "Artifact" }) {
  const [state, setState] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  if (!artifact) return null;
  const run = async () => {
    setBusy(true);
    const res = await onDownload(artifact);
    setState(res);
    setBusy(false);
  };
  return (
    <div className="artifact">
      <span className="badge info">{label}</span>
      <span className="name">{artifact.filename}</span>
      {artifact.content_type ? <span className="note">{artifact.content_type}</span> : null}
      <button className="btn small" onClick={run} disabled={busy}>
        {busy ? "Downloading…" : "Download"}
      </button>
      {state ? <StatusBadge status={state.status} /> : null}
      {state?.error ? <span className="note err">{state.error}</span> : null}
    </div>
  );
}

export function AnswerBlock({ response, stopReason }) {
  if (!response) return null;
  const refusal = stopReason === "out_of_scope" || stopReason === "no_context";
  return (
    <div>
      <div className={`answer${refusal ? " refusal" : ""}`}>{response}</div>
      {refusal ? (
        <div className="note warn">
          Refusal ({stopReason}) — Claude was not called.
          {stopReason === "no_context"
            ? " Index the Knowledge folder: uv run python scripts/index_rag_knowledge.py"
            : ""}
        </div>
      ) : null}
    </div>
  );
}

export function CitationsTable({ citations }) {
  if (!citations?.length) return <span className="note">No citations.</span>;
  return (
    <table className="data">
      <thead>
        <tr>
          <th>#</th>
          <th>Source</th>
          <th>Snippet</th>
        </tr>
      </thead>
      <tbody>
        {citations.map((c, i) => (
          <tr key={i}>
            <td>{i + 1}</td>
            <td>{c.source}</td>
            <td>{c.snippet}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function useAsync() {
  const [busy, setBusy] = React.useState(false);
  const [result, setResult] = React.useState(null);
  const run = React.useCallback(async (fn) => {
    setBusy(true);
    try {
      const res = await fn();
      setResult(res);
      return res;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, result, run, setResult };
}
