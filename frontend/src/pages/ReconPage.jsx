import React from "react";
import {
  downloadKnowledgeArtifact,
  reconAsk,
  reconDownloadReport,
  reconDownloadStatusUpdateReport,
  reconDownloadSummaryReport,
  reconExplain,
  reconGetRun,
  reconListRuns,
  reconRun,
} from "../api/endpoints.js";
import FileDropZone from "../components/FileDropZone.jsx";
import {
  AnswerBlock,
  ArtifactCard,
  Chips,
  CitationsTable,
  Endpoint,
  Field,
  JsonPanel,
  StatusBadge,
  useAsync,
} from "../components/ui.jsx";

const RA = "revenue_assurance";

function KeyValue({ obj }) {
  if (!obj || !Object.keys(obj).length) return <span className="note">—</span>;
  return (
    <div className="kv">
      {Object.entries(obj).map(([k, v]) => (
        <React.Fragment key={k}>
          <span className="k">{k}</span>
          <span className="v">{typeof v === "object" ? JSON.stringify(v) : String(v)}</span>
        </React.Fragment>
      ))}
    </div>
  );
}

function ExplanationView({ data, onDownload }) {
  if (!data) return null;
  return (
    <>
      <div className="row" style={{ marginBottom: "0.5rem" }}>
        <span className="badge info">output_kind: {data.output_kind}</span>
        <span className="badge">policy_hits: {data.policy_hits}</span>
        <span className="badge">model: {data.model}</span>
        <span className="badge">stop: {data.stop_reason}</span>
        <span className="badge">{data.claude_mocked ? "mock Claude" : "live Claude"}</span>
      </div>
      <div style={{ marginBottom: "0.5rem" }}>
        <span className="note">flag_types:</span> <Chips items={data.flag_types} />
      </div>
      <AnswerBlock response={data.response} stopReason={data.stop_reason} />
      <ArtifactCard
        artifact={data.artifact}
        label={data.output_kind?.toUpperCase()}
        onDownload={onDownload}
      />
      <h3 style={{ marginTop: "0.75rem" }}>Policy citations</h3>
      <CitationsTable citations={data.citations} />
    </>
  );
}

export default function ReconPage() {
  const [runDate, setRunDate] = React.useState("");
  const [reportKind, setReportKind] = React.useState("cashout");
  const [limit, setLimit] = React.useState(20);
  const [selectedId, setSelectedId] = React.useState("");
  const trigger = useAsync();
  const runs = useAsync();
  const detail = useAsync();
  const report = useAsync();
  const summaryReport = useAsync();
  const statusReport = useAsync();
  const explain = useAsync();
  const ask = useAsync();

  const [samplePerType, setSamplePerType] = React.useState(5);
  const [outputKind, setOutputKind] = React.useState("text");
  const [askQuery, setAskQuery] = React.useState(
    "Why are there AMOUNT_MISMATCH flags on GHIPSS and what does policy say we should do?",
  );

  const reloadRuns = React.useCallback(() => runs.run(() => reconListRuns(limit)), [runs, limit]);
  React.useEffect(() => {
    reloadRuns();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loadDetail = async (id) => {
    setSelectedId(String(id));
    await detail.run(() => reconGetRun(id));
  };

  const doRun = async () => {
    const res = await trigger.run(() =>
      reconRun(runDate || null, undefined, { report_kind: reportKind }),
    );
    if (res.ok) {
      reloadRuns();
      loadDetail(res.data.id);
    }
  };

  const runList = runs.result?.ok ? runs.result.data : [];
  const run = detail.result?.ok ? detail.result.data : null;
  const dlArtifact = (a) => downloadKnowledgeArtifact(RA, a.s3_path, a.filename);

  return (
    <div>
      <div className="page-head">
        <h2>Revenue Assurance · Reconciliation</h2>
        <p>
          All routes need department <span className="inline-code">revenue_assurance</span> +{" "}
          <span className="inline-code">revenue_assurance.read</span>; the Excel report also needs{" "}
          <span className="inline-code">revenue_assurance.generate_reports</span>.
        </p>
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>
            Trigger run <Endpoint method="POST" path="/revenue-assurance/reconciliation/run" />
          </h2>
          <Field
            label="run_date (optional)"
            hint="Reads source files from RECON_INCOMING_DIR; 409 if none are staged."
          >
            <input type="date" value={runDate} onChange={(e) => setRunDate(e.target.value)} />
          </Field>
          <Field label="report_kind" hint="Exactly one workbook per run.">
            <select value={reportKind} onChange={(e) => setReportKind(e.target.value)}>
              <option value="cashout">cashout</option>
              <option value="summary">summary</option>
              <option value="status_update">status_update</option>
            </select>
          </Field>
          <button className="btn" disabled={trigger.busy} onClick={doRun}>
            Run reconciliation
          </button>
          <JsonPanel result={trigger.result} />
          <h3 style={{ marginTop: "0.75rem" }}>Staged files (recon_incoming)</h3>
          <FileDropZone folder="recon_incoming" compact />
        </div>
        <div className="card">
          <h2>
            Runs <Endpoint method="GET" path="/revenue-assurance/reconciliation/runs" />
          </h2>
          <div className="row">
            <Field label="limit (1–200)">
              <input
                type="number"
                min={1}
                max={200}
                value={limit}
                onChange={(e) => setLimit(Number(e.target.value))}
              />
            </Field>
            <button className="btn secondary" disabled={runs.busy} onClick={reloadRuns}>
              Reload
            </button>
          </div>
          <table className="data">
            <thead>
              <tr>
                <th>id</th>
                <th>run_date</th>
                <th>status</th>
                <th>trigger</th>
                <th>report</th>
              </tr>
            </thead>
            <tbody>
              {runList.map((r) => (
                <tr
                  key={r.id}
                  className={`selectable${String(r.id) === selectedId ? " selected" : ""}`}
                  onClick={() => loadDetail(r.id)}
                >
                  <td>{r.id}</td>
                  <td>{r.run_date}</td>
                  <td>{r.status}</td>
                  <td>{r.trigger}</td>
                  <td>{r.report_available ? "yes" : "no"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!runs.result?.ok ? <JsonPanel result={runs.result} /> : null}
        </div>
      </div>

      <div className="card">
        <h2>
          Run detail <Endpoint method="GET" path="/revenue-assurance/reconciliation/runs/{id}" />
        </h2>
        <div className="row">
          <Field label="run_id">
            <input value={selectedId} onChange={(e) => setSelectedId(e.target.value)} />
          </Field>
          <button
            className="btn secondary"
            disabled={detail.busy || !selectedId}
            onClick={() => loadDetail(selectedId)}
          >
            Load
          </button>
          <button
            className="btn"
            disabled={report.busy || !selectedId}
            onClick={() => report.run(() => reconDownloadReport(selectedId))}
          >
            Download Excel report
          </button>
          <button
            className="btn secondary"
            disabled={summaryReport.busy || !selectedId}
            onClick={() => summaryReport.run(() => reconDownloadSummaryReport(selectedId))}
          >
            Summary (as-of)
          </button>
          <button
            className="btn secondary"
            disabled={statusReport.busy || !selectedId}
            onClick={() => statusReport.run(() => reconDownloadStatusUpdateReport(selectedId))}
          >
            Status update (full day)
          </button>
          {report.result ? <StatusBadge status={report.result.status} /> : null}
          {report.result?.error ? <span className="note err">{report.result.error}</span> : null}
        </div>
        {run ? (
          <div className="grid-2">
            <div>
              <h3>Summary</h3>
              <KeyValue
                obj={{
                  id: run.id,
                  run_date: run.run_date,
                  status: run.status,
                  trigger: run.trigger,
                  report_available: run.report_available,
                  summary_report_available: run.summary_report_available,
                  status_report_available: run.status_report_available,
                  created_at: run.created_at,
                  completed_at: run.completed_at,
                  error: run.error,
                }}
              />
              <h3>Files</h3>
              <table className="data">
                <tbody>
                  {(run.files || []).map((f, i) => (
                    <tr key={i}>
                      <td>{f.source_key}</td>
                      <td>{f.original_filename}</td>
                      <td>{f.business_date}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div>
              <h3>flags_summary</h3>
              <KeyValue obj={run.flags_summary} />
              <h3>totals</h3>
              <KeyValue obj={run.totals} />
            </div>
          </div>
        ) : null}
        <JsonPanel result={detail.result} />
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>
            Explain (Layer 2){" "}
            <Endpoint method="POST" path="/revenue-assurance/reconciliation/runs/{id}/explain" />
          </h2>
          <p className="note">
            Policy-grounded write-up for every flag type in the run. 409 if the run is not
            completed.
          </p>
          <div className="row">
            <Field label="sample_per_type (1–25)">
              <input
                type="number"
                min={1}
                max={25}
                value={samplePerType}
                onChange={(e) => setSamplePerType(Number(e.target.value))}
              />
            </Field>
            <Field label="output_kind">
              <select value={outputKind} onChange={(e) => setOutputKind(e.target.value)}>
                <option value="text">text</option>
                <option value="pdf">pdf</option>
                <option value="docx">docx</option>
              </select>
            </Field>
          </div>
          <button
            className="btn"
            disabled={explain.busy || !selectedId}
            onClick={() =>
              explain.run(() =>
                reconExplain(selectedId, {
                  sample_per_type: samplePerType,
                  output_kind: outputKind,
                }),
              )
            }
          >
            Explain run {selectedId || "—"}
          </button>
          <ExplanationView data={explain.result?.ok ? explain.result.data : null} onDownload={dlArtifact} />
          <JsonPanel result={explain.result} />
        </div>
        <div className="card">
          <h2>
            Ask about run{" "}
            <Endpoint method="POST" path="/revenue-assurance/reconciliation/runs/{id}/ask" />
          </h2>
          <p className="note">
            Free-form question; output format is inferred from wording ("as a PDF", "Word
            document"). Artifacts download through the RA knowledge route.
          </p>
          <Field label="query">
            <textarea value={askQuery} onChange={(e) => setAskQuery(e.target.value)} />
          </Field>
          <Field label="sample_per_type (1–25)">
            <input
              type="number"
              min={1}
              max={25}
              value={samplePerType}
              onChange={(e) => setSamplePerType(Number(e.target.value))}
            />
          </Field>
          <button
            className="btn"
            disabled={ask.busy || !selectedId}
            onClick={() =>
              ask.run(() =>
                reconAsk(selectedId, { query: askQuery, sample_per_type: samplePerType }),
              )
            }
          >
            Ask about run {selectedId || "—"}
          </button>
          <ExplanationView data={ask.result?.ok ? ask.result.data : null} onDownload={dlArtifact} />
          <JsonPanel result={ask.result} />
        </div>
      </div>
    </div>
  );
}
