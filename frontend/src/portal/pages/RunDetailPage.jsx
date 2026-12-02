import React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  downloadKnowledgeArtifact,
  reconCancelRun,
  reconDownloadReport,
  reconDownloadStatusUpdateReport,
  reconDownloadSummaryReport,
  reconExplain,
  reconFlags,
  reconGetRun,
} from "../../api/endpoints.js";
import { useAuth } from "../auth.jsx";
import { cleanSnippet, formatDate, formatDateTime, prettySource } from "../brand.js";
import { Alert, Card, DataTable, FileCard, Page, Pill, StatusPill } from "../components.jsx";
import { addReport } from "../reportsStore.js";
import { FlagPills, RunTypePill, flagLabel } from "./ReconciliationPage.jsx";

const RA = "revenue_assurance";

const SOURCE_NAMES = {
  interpay: "Interpay",
  interpush: "Interpush",
  ep_remit: "EP Remit",
  ghipss: "GHIPSS",
  tcs: "TCS",
  ar_airteltigo: "AirtelTigo",
  ep_voda: "EP Voda",
};

const FLAG_PAGE = 50;

const fmtAmount = (v) => {
  if (v === null || v === undefined || v === "") return "";
  const n = Number(v);
  return Number.isFinite(n) ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : String(v);
};

/** The individual transactions behind one flag type, paged from GET /runs/{id}/flags. */
function FlagRecords({ runId, flagType, onAsk }) {
  const [page, setPage] = React.useState({ records: [], total: 0, reported: 0, offset: 0, loading: true, error: null });

  const load = React.useCallback(
    async (offset) => {
      setPage((p) => ({ ...p, loading: true, error: null }));
      const res = await reconFlags(runId, { flag_type: flagType, limit: FLAG_PAGE, offset });
      if (res.ok) {
        setPage({
          records: res.data.records,
          total: res.data.total,
          reported: res.data.reported ?? res.data.total,
          offset,
          loading: false,
          error: null,
        });
      } else setPage((p) => ({ ...p, loading: false, error: res.error }));
    },
    [runId, flagType],
  );

  React.useEffect(() => {
    load(0);
  }, [load]);

  const { records, total, reported, offset, loading, error } = page;
  const label = flagLabel(flagType);
  return (
    <div className="pt-flag-records">
      <div className="pt-row" style={{ justifyContent: "space-between", margin: "0.75rem 0 0.4rem" }}>
        <strong className="pt-small">
          {total.toLocaleString()} {label} transaction{total === 1 ? "" : "s"}
          {total > FLAG_PAGE ? (
            <span className="pt-muted"> · showing {offset + 1}–{Math.min(offset + FLAG_PAGE, total)}</span>
          ) : null}
        </strong>
        <div className="pt-row" style={{ gap: "0.5rem" }}>
          {offset > 0 ? (
            <button className="pt-link small" onClick={() => load(Math.max(0, offset - FLAG_PAGE))} disabled={loading}>
              previous
            </button>
          ) : null}
          {offset + FLAG_PAGE < total ? (
            <button className="pt-link small" onClick={() => load(offset + FLAG_PAGE)} disabled={loading}>
              next
            </button>
          ) : null}
          {onAsk ? (
            <button className="pt-link small" onClick={() => onAsk(`What does policy say about the ${label} transactions in this run?`)}>
              ask about these
            </button>
          ) : null}
        </div>
      </div>
      {error ? <Alert tone="err">{error}</Alert> : null}
      {reported > total ? (
        <p className="pt-muted pt-small" style={{ margin: "0 0 0.4rem" }}>
          The run raised {reported.toLocaleString()} {label} flags; only {total.toLocaleString()} records are
          stored here. Sheet1 of the workbook lists every row.
        </p>
      ) : null}
      {loading && !records.length ? <p className="pt-muted pt-small">Loading…</p> : null}
      {!loading || records.length ? (
        <DataTable
          rows={records.map((r, i) => ({ id: `${offset}-${i}`, ...r }))}
          empty={`No stored ${label} records for this run (the workbook's Sheet1 has the full list).`}
          columns={[
            { key: "source", label: "Source", render: (r) => SOURCE_NAMES[r.source] || (r.source ? r.source.replace(/_/g, " ") : "Interpay") },
            { key: "key", label: "Key", render: (r) => <span className="mono">{r.key ?? "–"}</span> },
            { key: "row_number", label: "Row", render: (r) => r.row_number ?? "–" },
            { key: "amount", label: "Amount", render: (r) => <span className="mono">{fmtAmount(r.amount)}</span> },
            { key: "detail", label: "Detail" },
          ]}
        />
      ) : null}
    </div>
  );
}

/** Rows processed per source (the workbook holds the full control totals). */
function Totals({ totals }) {
  const counts = Object.entries(totals?.row_counts || {});
  if (!counts.length) return null;
  const grand = counts.reduce((n, [, v]) => n + (v?.total || 0), 0);
  return (
    <>
      <div className="pt-muted pt-small" style={{ margin: "0.75rem 0 0.35rem" }}>
        {grand.toLocaleString()} transactions processed
      </div>
      <dl className="pt-kv">
        {counts.map(([src, v]) => (
          <React.Fragment key={src}>
            <dt>{SOURCE_NAMES[src] || src.replace(/_/g, " ")}</dt>
            <dd>
              {(v?.total || 0).toLocaleString()} rows
              {v?.internal ? <span className="pt-muted"> · {v.internal.toLocaleString()} internal transfers excluded</span> : null}
            </dd>
          </React.Fragment>
        ))}
      </dl>
    </>
  );
}

export default function RunDetailPage() {
  const { runId } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();

  const [run, setRun] = React.useState(null);
  const [err, setErr] = React.useState(null);
  const [kind, setKind] = React.useState("text");
  const [explaining, setExplaining] = React.useState(false);
  const [explanation, setExplanation] = React.useState(null);
  const [flagType, setFlagType] = React.useState(null);

  const loadRun = React.useCallback(async () => {
    const res = await reconGetRun(runId);
    if (res.ok) {
      setRun(res.data);
      setErr(null);
    } else {
      setErr(res.status === 404 ? "This run does not exist." : res.error);
    }
    return res;
  }, [runId]);

  React.useEffect(() => {
    setRun(null);
    setErr(null);
    setExplanation(null);
    setFlagType(null);
    loadRun();
  }, [loadRun]);

  // The workbook is written after the engine finishes, so a page opened while the run
  // is still going would otherwise never show the Download button. Poll until the run
  // has settled and the report exists, and re-check whenever the tab regains focus.
  const settled =
    run &&
    (run.status === "failed" ||
      run.status === "cancelled" ||
      (run.status === "completed" && run.report_available));

  const [stopping, setStopping] = React.useState(false);
  const stopRun = async () => {
    if (!window.confirm(`Stop reconciliation run #${runId}? Partial results are discarded.`)) return;
    setStopping(true);
    const res = await reconCancelRun(runId);
    setStopping(false);
    if (res.ok) setRun(res.data);
    else if (res.status !== 409) setErr(res.error);
    loadRun();
  };
  React.useEffect(() => {
    if (!run || settled) return undefined;
    const timer = setInterval(loadRun, 5000);
    return () => clearInterval(timer);
  }, [run, settled, loadRun]);

  React.useEffect(() => {
    if (settled) return undefined;
    const onFocus = () => loadRun();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [settled, loadRun]);

  const explain = async () => {
    setExplaining(true);
    const res = await reconExplain(runId, { sample_per_type: 5, output_kind: kind });
    setExplaining(false);
    if (res.ok) {
      setExplanation(res.data);
      if (res.data.artifact && res.data.output_kind !== "text") {
        addReport(user, {
          kind: res.data.output_kind,
          title: `Run #${runId} explanation`,
          filename: res.data.artifact.filename,
          source: "reconciliation",
          department: RA,
          s3_path: res.data.artifact.s3_path,
          runId: Number(runId),
        });
      }
    } else {
      setExplanation({ error: res.error });
    }
  };

  const downloadWorkbook = async () => {
    const res = await reconDownloadReport(runId);
    if (res.ok) {
      addReport(user, {
        kind: "xlsx",
        title: `Reconciliation workbook · run #${runId}`,
        filename: `reconciliation_run_${runId}.xlsx`,
        source: "reconciliation",
        runId: Number(runId),
        runDate: run?.run_date,
      });
    }
    return res;
  };

  const downloadOvaReport = async (kind) => {
    const res =
      kind === "summary"
        ? await reconDownloadSummaryReport(runId)
        : await reconDownloadStatusUpdateReport(runId);
    if (res.ok) {
      addReport(user, {
        kind: "xlsx",
        title:
          kind === "summary"
            ? `Merchant & OVA Summary (as-of) · run #${runId}`
            : `Merchant & OVA Status update · run #${runId}`,
        filename:
          kind === "summary"
            ? `merchant_ova_summary_run_${runId}.xlsx`
            : `merchant_ova_status_run_${runId}.xlsx`,
        source: "reconciliation",
        runId: Number(runId),
        runDate: run?.run_date,
      });
    }
    return res;
  };

  const discuss = (ask) =>
    navigate(
      `/assistant?run=${runId}&runDate=${encodeURIComponent(run?.run_date || "")}${
        ask ? `&ask=${encodeURIComponent(ask)}` : ""
      }`,
    );

  return (
    <Page
      crumbs={[{ label: "Reconciliation", to: "/reconciliation" }, { label: `Run #${runId}` }]}
      title={run?.run_type === "weekly" ? `Run #${runId} · Weekly` : `Run #${runId}`}
      subtitle={
        run
          ? `${run.run_type === "weekly" ? "Weekly reconciliation" : "Daily reconciliation"} · business date ${formatDate(
              run.run_date,
            )} · started ${formatDateTime(run.created_at)}`
          : ""
      }
      actions={
        run?.status === "completed" ? (
          <>
            <button className="pt-btn" onClick={() => discuss()}>
              Discuss in Assistant
            </button>
            {run.report_available ? (
              <button
                className="pt-btn primary"
                onClick={async () => {
                  const res = await downloadWorkbook();
                  if (!res.ok) setErr(res.error);
                }}
              >
                Download workbook
              </button>
            ) : (
              <button className="pt-btn" onClick={loadRun}>
                Refresh
              </button>
            )}
            {run.summary_report_available ? (
              <button
                className="pt-btn"
                onClick={async () => {
                  const res = await downloadOvaReport("summary");
                  if (!res.ok) setErr(res.error);
                }}
              >
                Summary (as-of)
              </button>
            ) : null}
            {run.status_report_available ? (
              <button
                className="pt-btn"
                onClick={async () => {
                  const res = await downloadOvaReport("status");
                  if (!res.ok) setErr(res.error);
                }}
              >
                Status update (full day)
              </button>
            ) : null}
          </>
        ) : run?.status === "running" || run?.status === "queued" ? (
          <>
            <button className="pt-btn" onClick={loadRun}>
              Refresh
            </button>
            {run.cancel_requested ? (
              <span className="pt-muted pt-small">Stopping…</span>
            ) : (
              <button className="pt-btn danger" onClick={stopRun} disabled={stopping}>
                {stopping ? "Stopping…" : run.status === "queued" ? "Cancel run" : "Stop reconciliation"}
              </button>
            )}
          </>
        ) : run ? (
          <button className="pt-btn" onClick={loadRun}>
            Refresh
          </button>
        ) : null
      }
    >
      {err ? <Alert tone="err">{err}</Alert> : null}
      {!run && !err ? <p className="pt-muted">Loading…</p> : null}
      {run && !settled ? (
        <p className="pt-muted pt-small" style={{ marginTop: 0 }}>
          {run.status === "completed"
            ? "Preparing the workbook — the download appears here when it is ready."
            : run.cancel_requested
              ? "Stop requested — the run ends at its next checkpoint (a few seconds)."
              : run.status === "queued"
                ? "Waiting for a run slot — other reconciliations are ahead of this one."
                : "Reconciliation still running — the workbook download appears here when it finishes."}{" "}
          This page checks every few seconds.
        </p>
      ) : null}
      {run?.status === "cancelled" ? (
        <Alert tone="warn">This run was stopped before it finished. {run.error}</Alert>
      ) : null}
      {run ? (
        <>
          <div className="pt-grid-2" style={{ marginBottom: "1rem" }}>
            <Card title="Summary">
              <div className="pt-row" style={{ marginBottom: "0.75rem" }}>
                <StatusPill status={run.status} />
                <RunTypePill runType={run.run_type} />
                <Pill tone="muted">{run.trigger === "manual" ? "started manually" : run.trigger}</Pill>
                {run.completed_at ? <span className="pt-muted pt-small">finished {formatDateTime(run.completed_at)}</span> : null}
              </div>
              {run.error && run.status !== "cancelled" ? <Alert tone="err">{run.error}</Alert> : null}
              {run.totals?.warnings?.length ? (
                <Alert tone="warn">
                  <strong>Check the staged files</strong>
                  <ul>
                    {run.totals.warnings.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                </Alert>
              ) : null}
              <Totals totals={run.totals} />
            </Card>
            <Card title="Flags raised">
              <FlagPills
                flags={run.flags_summary}
                muted="No discrepancies were flagged in this run."
                onSelect={setFlagType}
                selected={flagType}
              />
              {Object.values(run.flags_summary || {}).some(Boolean) ? (
                <p className="pt-muted pt-small" style={{ marginBottom: 0 }}>
                  {run.run_type === "weekly" && run.flags_summary?.CONFLICT_AT_GATEWAY ? (
                    <>
                      Weekly rule: GHIPSS rows that are <em>conflict at gateway</em> in Interpay are
                      excluded from the totals and filed on Sheet1.{" "}
                    </>
                  ) : null}
                  Click a flag to list its transactions, use <strong>Explain</strong> below for what
                  RA policy requires, or ask follow-up questions in the Assistant.
                </p>
              ) : null}
            </Card>
          </div>

          {flagType ? (
            <Card
              title={`${flagLabel(flagType)} transactions`}
              actions={
                <button className="pt-link small" onClick={() => setFlagType(null)}>
                  close
                </button>
              }
            >
              <FlagRecords runId={runId} flagType={flagType} onAsk={run.status === "completed" ? discuss : null} />
            </Card>
          ) : null}

          <Card title="Source files">
            <DataTable
              rows={(run.files || []).map((f, i) => ({ id: i, ...f }))}
              empty="No source files were recorded for this run."
              columns={[
                { key: "source_key", label: "Source", render: (f) => f.source_key?.replace(/_/g, " ") },
                { key: "original_filename", label: "File" },
                { key: "business_date", label: "Business date", render: (f) => formatDate(f.business_date) },
              ]}
            />
          </Card>

          {run.status === "completed" ? (
            <Card
              title="Explain this run"
              actions={
                <>
                  <select className="pt-select compact" value={kind} onChange={(e) => setKind(e.target.value)}>
                    <option value="text">On screen</option>
                    <option value="pdf">As a PDF</option>
                    <option value="docx">As a Word document</option>
                  </select>
                  <button className="pt-btn primary" onClick={explain} disabled={explaining}>
                    {explaining ? "Preparing…" : "Explain all flags"}
                  </button>
                </>
              }
            >
              {!explanation ? (
                <p className="pt-muted pt-small" style={{ margin: 0 }}>
                  The assistant reviews a sample of each flag type against the Revenue Assurance
                  policy library and explains what happened and what to do next.
                </p>
              ) : explanation.error ? (
                <Alert tone="err">{explanation.error}</Alert>
              ) : (
                <>
                  {explanation.flag_types?.length ? (
                    <div className="pt-pills" style={{ marginBottom: "0.75rem" }}>
                      {explanation.flag_types.map((f) => (
                        <Pill key={f} tone="warn">
                          {f.replace(/_/g, " ").toLowerCase()}
                        </Pill>
                      ))}
                      {typeof explanation.policy_hits === "number" ? (
                        <Pill tone="muted">{explanation.policy_hits} policy passages consulted</Pill>
                      ) : null}
                    </div>
                  ) : null}
                  {explanation.artifact && explanation.output_kind !== "text" ? (
                    <FileCard
                      kind={explanation.output_kind}
                      title={explanation.output_kind === "pdf" ? "PDF explanation" : "Word explanation"}
                      name={explanation.artifact.filename}
                      onDownload={() =>
                        downloadKnowledgeArtifact(RA, explanation.artifact.s3_path, explanation.artifact.filename)
                      }
                    />
                  ) : null}
                  {explanation.claude_mocked && explanation.citations?.length ? (
                    <div className="ws-grounded" style={{ marginTop: "0.75rem" }}>
                      <div className="ws-grounded-lead">Relevant Revenue Assurance policy passages:</div>
                      {explanation.citations.slice(0, 4).map((c, i) => (
                        <div key={i} className="ws-passage">
                          <span className="ws-passage-src">{prettySource(c.source)}</span>
                          {cleanSnippet(c.snippet)}
                        </div>
                      ))}
                    </div>
                  ) : explanation.output_kind === "text" ? (
                    <p style={{ whiteSpace: "pre-wrap", margin: "0.5rem 0 0" }}>{explanation.response}</p>
                  ) : null}
                  <div className="pt-row" style={{ marginTop: "0.9rem" }}>
                    <button className="pt-btn small" onClick={() => discuss()}>
                      Ask a follow-up in the Assistant
                    </button>
                    <Link className="pt-link small" to="/reports">
                      see my reports
                    </Link>
                  </div>
                </>
              )}
            </Card>
          ) : null}
        </>
      ) : null}
    </Page>
  );
}
