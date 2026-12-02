import React from "react";
import {
  SOURCE_KEYS,
  chatCreate,
  chatGenerateReport,
  chatGet,
  chatGetArtifact,
  chatRegisterFiles,
  chatUpload,
  downloadArtifactByPath,
} from "../api/endpoints.js";
import { Endpoint, Field, JsonPanel, StatusBadge, useAsync } from "../components/ui.jsx";

export default function ReconChatPage() {
  const [chatId, setChatId] = React.useState("");
  const create = useAsync();
  const get = useAsync();
  const upload = useAsync();
  const register = useAsync();
  const generate = useAsync();
  const artifact = useAsync();
  const dl = useAsync();

  const [uploadKey, setUploadKey] = React.useState(SOURCE_KEYS[0]);
  const [uploadFile, setUploadFile] = React.useState(null);
  const [registerRows, setRegisterRows] = React.useState([
    { source_key: "interpay", s3_path: "s3://mock-bucket/recon/incoming/Interpay.xlsx", original_filename: "" },
  ]);
  const [prompt, setPrompt] = React.useState(
    "Reconcile these cashout files and highlight anything above GHS 10,000.",
  );
  const [runDate, setRunDate] = React.useState("");

  const chat = get.result?.ok ? get.result.data : null;
  const refreshChat = (id = chatId) => id && get.run(() => chatGet(id));

  const doCreate = async () => {
    const res = await create.run(chatCreate);
    if (res.ok) {
      setChatId(res.data.chat_id);
      get.run(() => chatGet(res.data.chat_id));
    }
  };

  const doUpload = async () => {
    const res = await upload.run(() => chatUpload(chatId, uploadKey, uploadFile));
    if (res.ok) refreshChat();
  };

  const doRegister = async () => {
    const files = registerRows
      .filter((r) => r.source_key && r.s3_path)
      .map((r) => ({
        source_key: r.source_key,
        s3_path: r.s3_path,
        original_filename: r.original_filename || undefined,
      }));
    const res = await register.run(() => chatRegisterFiles(chatId, files));
    if (res.ok) refreshChat();
  };

  const doGenerate = async () => {
    const body = { prompt };
    if (runDate) body.run_date = runDate;
    const res = await generate.run(() => chatGenerateReport(chatId, body));
    if (res.ok) refreshChat();
  };

  const updateRow = (i, patch) =>
    setRegisterRows(registerRows.map((r, idx) => (idx === i ? { ...r, ...patch } : r)));

  const genOut = generate.result?.ok ? generate.result.data : null;
  const artifactOut = artifact.result?.ok ? artifact.result.data : chat?.artifact || genOut?.artifact;

  return (
    <div>
      <div className="page-head">
        <h2>Revenue Assurance · Recon chat</h2>
        <p>
          Chat-driven recon: create a chat, attach the 7 source files (upload or register
          existing mock-S3 paths), then generate. Needs{" "}
          <span className="inline-code">revenue_assurance.read</span>; artifact download also needs{" "}
          <span className="inline-code">revenue_assurance.generate_reports</span>.
        </p>
      </div>

      <div className="card">
        <div className="row">
          <button className="btn" disabled={create.busy} onClick={doCreate}>
            Create chat <Endpoint method="POST" path="/revenue-assurance/chats" />
          </button>
          <Field label="chat_id">
            <input value={chatId} onChange={(e) => setChatId(e.target.value)} />
          </Field>
          <button className="btn secondary" disabled={get.busy || !chatId} onClick={() => refreshChat()}>
            Load chat <Endpoint method="GET" path="/revenue-assurance/chats/{id}" />
          </button>
        </div>
        <JsonPanel result={create.result} title="Create response" />
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>
            Upload file <Endpoint method="POST" path="/revenue-assurance/chats/{id}/upload" />
          </h2>
          <p className="note">Multipart: source_key + file. 400 for unknown source_key.</p>
          <Field label="source_key">
            <select value={uploadKey} onChange={(e) => setUploadKey(e.target.value)}>
              {SOURCE_KEYS.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </Field>
          <Field label="file (.xlsx / .csv)">
            <input type="file" onChange={(e) => setUploadFile(e.target.files?.[0] || null)} />
          </Field>
          <button className="btn" disabled={upload.busy || !chatId || !uploadFile} onClick={doUpload}>
            Upload
          </button>
          <JsonPanel result={upload.result} />
        </div>

        <div className="card">
          <h2>
            Register S3 paths <Endpoint method="POST" path="/revenue-assurance/chats/{id}/files" />
          </h2>
          <p className="note">For files already in the mock S3 store (e.g. staged incoming files).</p>
          {registerRows.map((row, i) => (
            <div className="row" key={i}>
              <select
                value={row.source_key}
                onChange={(e) => updateRow(i, { source_key: e.target.value })}
              >
                {SOURCE_KEYS.map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
              <input
                style={{ flex: 1 }}
                placeholder="s3://mock-bucket/..."
                value={row.s3_path}
                onChange={(e) => updateRow(i, { s3_path: e.target.value })}
              />
              <input
                style={{ width: 140 }}
                placeholder="original filename"
                value={row.original_filename}
                onChange={(e) => updateRow(i, { original_filename: e.target.value })}
              />
              <button
                className="btn small danger"
                onClick={() => setRegisterRows(registerRows.filter((_, idx) => idx !== i))}
              >
                ×
              </button>
            </div>
          ))}
          <div className="actions">
            <button
              className="btn small secondary"
              onClick={() =>
                setRegisterRows([
                  ...registerRows,
                  { source_key: SOURCE_KEYS[registerRows.length % SOURCE_KEYS.length], s3_path: "", original_filename: "" },
                ])
              }
            >
              + row
            </button>
            <button className="btn" disabled={register.busy || !chatId} onClick={doRegister}>
              Register
            </button>
          </div>
          <JsonPanel result={register.result} />
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>
            Generate report{" "}
            <Endpoint method="POST" path="/revenue-assurance/chats/{id}/generate-report" />
          </h2>
          <Field label="prompt">
            <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} />
          </Field>
          <Field label="run_date (optional)">
            <input type="date" value={runDate} onChange={(e) => setRunDate(e.target.value)} />
          </Field>
          <button className="btn" disabled={generate.busy || !chatId} onClick={doGenerate}>
            Generate
          </button>
          {genOut ? (
            <div className="answer" style={{ marginTop: "0.75rem" }}>
              <div className="row" style={{ marginBottom: "0.5rem" }}>
                <span className="badge info">run #{genOut.run_id}</span>
                <span className="badge">{genOut.claude_mocked ? "mock Claude" : "live Claude"}</span>
              </div>
              {genOut.assistant_message}
            </div>
          ) : null}
          <JsonPanel result={generate.result} />
        </div>

        <div className="card">
          <h2>
            Chat state & artifact{" "}
            <Endpoint method="GET" path="/revenue-assurance/chats/{id}/artifact" />
          </h2>
          {chat ? (
            <>
              <table className="data">
                <thead>
                  <tr>
                    <th>source_key</th>
                    <th>filename</th>
                    <th>s3_path</th>
                  </tr>
                </thead>
                <tbody>
                  {chat.files.map((f) => (
                    <tr key={f.source_key + f.s3_path}>
                      <td>{f.source_key}</td>
                      <td>{f.original_filename}</td>
                      <td className="mono">{f.s3_path}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {chat.last_prompt ? (
                <p className="note">
                  last_prompt: <em>{chat.last_prompt}</em>
                </p>
              ) : null}
            </>
          ) : (
            <p className="note">No chat loaded.</p>
          )}
          <div className="row" style={{ marginTop: "0.5rem" }}>
            <button
              className="btn secondary"
              disabled={artifact.busy || !chatId}
              onClick={() => artifact.run(() => chatGetArtifact(chatId))}
            >
              Fetch artifact metadata (404 if none)
            </button>
          </div>
          {artifactOut ? (
            <div className="artifact">
              <span className="name">{artifactOut.filename}</span>
              <span className="note">{artifactOut.s3_path}</span>
              <button
                className="btn small"
                disabled={dl.busy}
                onClick={() =>
                  dl.run(() => downloadArtifactByPath(artifactOut.s3_path, artifactOut.filename))
                }
              >
                Download <Endpoint method="GET" path="/revenue-assurance/artifacts/download" />
              </button>
              {dl.result ? <StatusBadge status={dl.result.status} /> : null}
              {dl.result?.error ? <span className="note err">{dl.result.error}</span> : null}
            </div>
          ) : null}
          <JsonPanel result={artifact.result} />
        </div>
      </div>
    </div>
  );
}
