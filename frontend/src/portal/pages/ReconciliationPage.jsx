import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { deleteFile, formatBytes, listFiles, uploadMany } from "../../api/console.js";
import { RUN_ACTIVE, RUN_SETTLED, reconCancelRun, reconGetRun, reconListRuns, reconRun } from "../../api/endpoints.js";
import FileDropZone from "../../components/FileDropZone.jsx";
import { formatDate, formatDateTime } from "../brand.js";
import { Alert, Card, DataTable, Page, Pill, StatusPill } from "../components.jsx";
import {
  SOURCE_LABELS,
  batchDateFor,
  detectSource,
  groupBatches,
  isSupportedFile,
  toBatchFolder,
} from "../recon/businessDate.js";

const FOLDER = "recon_incoming";

export const FLAG_LABELS = {
  DUPLICATE: "duplicate",
  MISSING_IN_INTERPAY: "missing in Interpay",
  MISSING_IN_COUNTERPARTY: "missing in counterparty",
  STATUS_MISMATCH: "status mismatch",
  AMOUNT_MISMATCH: "amount mismatch",
  CONTROL_TOTAL_MISMATCH: "control total mismatch",
  CONFLICT_AT_GATEWAY: "conflict at gateway (weekly)",
};

export const flagLabel = (k) => FLAG_LABELS[k] || String(k).replace(/_/g, " ").toLowerCase();

/**
 * Flag-type chips with counts. Pass `onSelect` to make them clickable
 * (`selected` highlights the active one).
 */
export function FlagPills({ flags, muted = "No flags", onSelect, selected }) {
  const entries = Object.entries(flags || {}).filter(([, v]) => v);
  if (!entries.length) return <span className="pt-muted pt-small">{muted}</span>;
  return (
    <div className="pt-pills">
      {entries.map(([k, v]) =>
        onSelect ? (
          <button
            type="button"
            key={k}
            className={`pt-pill warn pt-pill-btn${selected === k ? " active" : ""}`}
            onClick={(e) => {
              e.stopPropagation();
              onSelect(selected === k ? null : k);
            }}
            title={`Show the ${flagLabel(k)} transactions`}
          >
            {flagLabel(k)} · {v}
          </button>
        ) : (
          <Pill key={k} tone="warn">
            {flagLabel(k)} · {v}
          </Pill>
        ),
      )}
    </div>
  );
}

/** "Weekly" marker for runs that applied the success-only GHIPSS rule. */
export function RunTypePill({ runType }) {
  if (runType !== "weekly") return null;
  return <Pill tone="accent">Weekly</Pill>;
}

function SourcePills({ sources }) {
  if (!sources?.length) return <span className="pt-muted pt-small">No recognised exports</span>;
  return (
    <div className="pt-pills">
      {sources.map((s) => (
        <Pill key={s} tone={s === "interpay" ? "accent" : "muted"}>
          {SOURCE_LABELS[s] || s}
        </Pill>
      ))}
    </div>
  );
}

/** Files picked but not yet uploaded: confirm the business date, then stage. */
function PendingBatch({ pending, onChange, onStage, onCancel, busy }) {
  const recognised = pending.files.filter((f) => detectSource(f.name));
  const ignored = pending.files.filter((f) => !detectSource(f.name));
  const hasInterpay = recognised.some((f) => detectSource(f.name) === "interpay");
  return (
    <div className="pt-pending">
      <div className="pt-row" style={{ justifyContent: "space-between" }}>
        <strong>
          {pending.folderName ? (
            <>
              Folder <span className="inline-code">{pending.folderName}</span>
            </>
          ) : (
            `${pending.files.length} file${pending.files.length === 1 ? "" : "s"} selected`
          )}
        </strong>
        <button className="pt-link small" onClick={onCancel} disabled={busy}>
          cancel
        </button>
      </div>
      <ul className="pt-list pt-small">
        {recognised.map((f) => (
          <li key={f.name}>
            <span className="mono">{f.name}</span>
            <small>
              {SOURCE_LABELS[detectSource(f.name)]} · {formatBytes(f.size)}
            </small>
          </li>
        ))}
        {ignored.map((f) => (
          <li key={f.name} className="pt-muted">
            <span className="mono">{f.name}</span>
            <small>not a recognised export — will be skipped</small>
          </li>
        ))}
      </ul>
      <label className="pt-label">
        Business date for this batch
        <input
          className="pt-input"
          type="date"
          value={pending.date || ""}
          onChange={(e) => onChange({ ...pending, date: e.target.value })}
        />
      </label>
      <p className="pt-muted pt-small" style={{ marginTop: 0 }}>
        {pending.dateFrom === "folder"
          ? "Taken from the folder name."
          : pending.dateFrom === "interpay"
            ? "Taken from the Interpay export; change it if the folder is for another day."
            : "No date could be read from the folder or the Interpay file — please pick one."}
      </p>
      {!hasInterpay ? (
        <Alert tone="info">
          No Interpay export in this batch. You can still stage it, but a reconciliation needs
          Interpay to run.
        </Alert>
      ) : null}
      <div className="pt-row">
        <button
          className="pt-btn primary"
          onClick={onStage}
          disabled={busy || !pending.date || !recognised.length}
        >
          {busy ? "Staging…" : `Stage ${recognised.length} file${recognised.length === 1 ? "" : "s"}`}
        </button>
        {pending.date ? (
          <span className="pt-muted pt-small">
            Saved under <span className="inline-code">{toBatchFolder(pending.date)}</span>
          </span>
        ) : null}
      </div>
    </div>
  );
}

function StagedBatches({ batches, selected, onSelect, onRemove, busy }) {
  if (!batches.length) {
    return <p className="pt-muted pt-small">Nothing staged yet.</p>;
  }
  return (
    <ul className="pt-list pt-batches">
      {batches.map((b) => {
        const key = b.folder || "__loose__";
        const isSel = selected === key;
        return (
          <li
            key={key}
            className={`pt-batch${isSel ? " selected" : ""}`}
            onClick={() => onSelect(key)}
            role="button"
            tabIndex={0}
          >
            <div className="pt-row" style={{ justifyContent: "space-between", gap: "0.5rem" }}>
              <div>
                <strong>
                  {b.folder ? formatDate(b.date) : "Unsorted files"}
                  {b.folder ? (
                    <span className="pt-muted pt-small"> · {b.folder}</span>
                  ) : null}
                </strong>
                <div className="pt-muted pt-small">
                  {b.files.length} file{b.files.length === 1 ? "" : "s"}
                  {!b.folder ? " · dated individually from their names" : ""}
                  {b.spanDays > 1 ? ` · Interpay covers ${b.spanDays} days` : ""}
                </div>
              </div>
              <button
                className="pt-link small"
                disabled={busy}
                onClick={(e) => {
                  e.stopPropagation();
                  onRemove(b);
                }}
              >
                remove
              </button>
            </div>
            <SourcePills sources={b.sources} />
          </li>
        );
      })}
    </ul>
  );
}

export default function ReconciliationPage() {
  const navigate = useNavigate();

  const [batches, setBatches] = React.useState([]);
  const [stagedErr, setStagedErr] = React.useState(null);
  const [selected, setSelected] = React.useState(null);
  const [pending, setPending] = React.useState(null);
  const [staging, setStaging] = React.useState(false);
  const [stageMsg, setStageMsg] = React.useState(null);

  const [runDate, setRunDate] = React.useState("");
  const [runType, setRunType] = React.useState("daily");
  const [runTypeFrom, setRunTypeFrom] = React.useState(null); // "batch" | "manual" | null
  const [reportKind, setReportKind] = React.useState("cashout");
  const [busy, setBusy] = React.useState(false);
  const [msg, setMsg] = React.useState(null);
  const [runs, setRuns] = React.useState([]);
  const [runsErr, setRunsErr] = React.useState(null);

  const loadStaged = React.useCallback(async () => {
    const res = await listFiles(FOLDER);
    if (!res.ok) {
      setStagedErr(res.error);
      return [];
    }
    setStagedErr(null);
    const grouped = groupBatches(res.data.files);
    setBatches(grouped);
    return grouped;
  }, []);

  const loadRuns = React.useCallback(async () => {
    const res = await reconListRuns(20);
    if (res.ok) {
      setRuns(res.data);
      setRunsErr(null);
    } else setRunsErr(res.error);
  }, []);

  /** Pre-select Daily/Weekly from the batch's Interpay export window. */
  const applyBatchRunType = (b) => {
    setRunType(b?.runType || "daily");
    setRunTypeFrom(b ? "batch" : null);
  };

  React.useEffect(() => {
    loadRuns();
    loadStaged().then((grouped) => {
      const first = grouped.find((b) => b.folder);
      if (first) {
        setSelected(first.folder);
        setRunDate(first.date || "");
        applyBatchRunType(first);
      }
    });
  }, [loadRuns, loadStaged]);

  const selectBatch = (key) => {
    setSelected(key);
    const b = batches.find((x) => (x.folder || "__loose__") === key);
    if (b?.date) setRunDate(b.date);
    applyBatchRunType(b);
  };

  const chooseRunType = (t) => {
    setRunType(t);
    setRunTypeFrom("manual");
  };

  const pick = (files, folderName) => {
    const supported = files.filter((f) => isSupportedFile(f.name));
    if (!supported.length) {
      setStageMsg({ ok: false, text: "None of those files are Excel or CSV exports." });
      return;
    }
    const fromFolder = folderName ? batchDateFor(folderName, []) : null;
    const date = fromFolder || batchDateFor("", supported);
    setStageMsg(null);
    setPending({
      files: supported,
      folderName,
      date: date || "",
      dateFrom: fromFolder ? "folder" : date ? "interpay" : null,
    });
  };

  const stage = async () => {
    if (!pending?.date) return;
    setStaging(true);
    const folder = toBatchFolder(pending.date);
    const files = pending.files.filter((f) => detectSource(f.name));
    const results = await uploadMany(FOLDER, files, folder);
    const failed = results.filter((r) => !r.ok);
    setStaging(false);
    setPending(null);
    setStageMsg(
      failed.length
        ? { ok: false, text: `${failed.length} file(s) failed: ${failed.map((r) => r.name).join(", ")}` }
        : { ok: true, text: `${results.length} file(s) staged for ${formatDate(pending.date)}.` },
    );
    const grouped = await loadStaged();
    setSelected(folder);
    setRunDate(pending.date);
    applyBatchRunType(grouped.find((b) => b.folder === folder));
  };

  const removeBatch = async (b) => {
    setStaging(true);
    if (b.folder) {
      await deleteFile(FOLDER, b.folder);
    } else {
      for (const f of b.files) await deleteFile(FOLDER, f.relPath);
    }
    setStaging(false);
    const grouped = await loadStaged();
    if (selected === (b.folder || "__loose__")) {
      const next = grouped.find((x) => x.folder);
      setSelected(next ? next.folder : null);
      setRunDate(next?.date || "");
      applyBatchRunType(next || null);
    }
  };

  const selectedBatch = batches.find((x) => (x.folder || "__loose__") === selected) || null;
  const hasInterpay = selectedBatch
    ? selectedBatch.sources.includes("interpay")
    : batches.some((b) => b.sources.includes("interpay"));

  const label = runType === "weekly" ? "Weekly" : "Daily";

  const finishMessage = (data) => {
    const id = data.id;
    if (data.status === "completed") {
      return { ok: true, text: `${label} run #${id} finished.`, id, warnings: data.totals?.warnings || [] };
    }
    if (data.status === "cancelled") {
      return { ok: false, tone: "warn", text: `Run #${id} was stopped. ${data.error || ""}`.trim(), id };
    }
    return { ok: false, text: `Run #${id} failed: ${data.error || "unknown error"}`, id };
  };

  const progressText = (id, status) =>
    status === "queued"
      ? `${label} run #${id} is queued — it starts as soon as a run slot is free…`
      : `${label} run #${id} is running…`;

  // Poll a queued/running run until it settles; keeps the runs table in step.
  const watchRun = async (id) => {
    let data = null;
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      const res = await reconGetRun(id);
      if (!res.ok) {
        setMsg({ ok: false, text: `Lost track of run #${id}: ${res.error}`, id });
        return;
      }
      data = res.data;
      if (RUN_SETTLED.has(data.status)) break;
      setMsg((m) =>
        m?.id === id ? { ...m, cancelling: data.cancel_requested, text: progressText(id, data.status) } : m,
      );
      loadRuns();
    }
    setMsg(finishMessage(data));
    loadRuns();
  };

  const stopRun = async (id) => {
    const res = await reconCancelRun(id);
    if (res.ok) {
      setMsg((m) => (m?.id === id ? { ...m, cancelling: true } : m));
    } else if (res.status !== 409) {
      setMsg({ ok: false, text: `Could not stop run #${id}: ${res.error}`, id });
    }
    loadRuns();
  };

  const run = async () => {
    if (!runDate) {
      setMsg({ ok: false, text: "Choose the business date to reconcile." });
      return;
    }
    setBusy(true);
    setMsg(null);
    const res = await reconRun(runDate, runType, { report_kind: reportKind });
    if (!res.ok) {
      setBusy(false);
      setMsg({
        ok: false,
        text:
          res.status === 409
            ? `Nothing to reconcile: ${res.error}`
            : res.status === 403
              ? "Your role is not allowed to run reconciliation."
              : res.status === 429
                ? `The reconciliation queue is full right now. ${res.error}`
                : res.error,
      });
      return;
    }
    const id = res.data.id;
    setMsg({ ok: true, running: true, text: progressText(id, res.data.status), id });
    loadRuns();
    try {
      await watchRun(id);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Page
      title="Cashout reconciliation"
      subtitle="Stage the day's exports as one batch, run the reconciliation, then review and explain each run."
    >
      <div className="pt-grid-2" style={{ marginBottom: "1rem" }}>
        <Card title={<><span className="pt-step-num">1</span>Stage source exports</>}>
          <p className="pt-muted pt-small" style={{ marginTop: 0 }}>
            Drop the whole day's folder (for example{" "}
            <span className="inline-code">06.11.2026</span>) or the individual files. Interpay is
            required; Interpush, EP Remit, GHIPSS, TCS, AirtelTigo and EP Voda are optional. All
            files in a batch are reconciled under one business date.
          </p>
          {pending ? (
            <PendingBatch
              pending={pending}
              onChange={setPending}
              onStage={stage}
              onCancel={() => setPending(null)}
              busy={staging}
            />
          ) : (
            <FileDropZone folder={FOLDER} compact onPick={pick} />
          )}
          {stageMsg ? <Alert tone={stageMsg.ok ? "ok" : "err"}>{stageMsg.text}</Alert> : null}
          {stagedErr ? <Alert tone="err">{stagedErr}</Alert> : null}
          <div className="pt-row" style={{ justifyContent: "space-between", marginTop: "0.75rem" }}>
            <strong className="pt-small">Staged batches</strong>
            <button className="pt-link small" onClick={loadStaged}>
              refresh
            </button>
          </div>
          <StagedBatches
            batches={batches}
            selected={selected}
            onSelect={selectBatch}
            onRemove={removeBatch}
            busy={staging}
          />
        </Card>
        <Card title={<><span className="pt-step-num">2</span>Run reconciliation</>}>
          <label className="pt-label">
            Business date
            <input
              className="pt-input"
              type="date"
              value={runDate}
              onChange={(e) => setRunDate(e.target.value)}
            />
          </label>
          <p className="pt-muted pt-small" style={{ marginTop: 0 }}>
            {selectedBatch?.folder
              ? `Using the ${formatDate(selectedBatch.date)} batch. Pick another batch on the left to change it.`
              : "Select a staged batch on the left, or type the date to reconcile."}
          </p>
          <div className="pt-label">
            Run type
            <div className="pt-seg" role="radiogroup" aria-label="Run type">
              <button
                type="button"
                role="radio"
                aria-checked={runType === "daily"}
                className={runType === "daily" ? "active" : ""}
                onClick={() => chooseRunType("daily")}
                disabled={busy}
              >
                Daily
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={runType === "weekly"}
                className={runType === "weekly" ? "active" : ""}
                onClick={() => chooseRunType("weekly")}
                disabled={busy}
              >
                Weekly
              </button>
            </div>
          </div>
          <p className="pt-muted pt-small" style={{ marginTop: "0.25rem" }}>
            {runType === "weekly"
              ? "Weekly: GHIPSS counts success only; conflict-at-gateway and N/A rows are filed on Sheet1 instead of the totals."
              : "Daily: all GHIPSS rows (success and conflict at gateway) are reconciled."}
            {runTypeFrom === "batch" && selectedBatch?.range ? (
              <>
                {" "}
                Suggested from the Interpay export ({formatDate(selectedBatch.range.start)} to{" "}
                {formatDate(selectedBatch.range.end)}, {selectedBatch.spanDays} day{selectedBatch.spanDays === 1 ? "" : "s"}).
              </>
            ) : null}
          </p>
          <div className="pt-label">
            Workbook
            <div className="pt-seg" role="radiogroup" aria-label="Report workbook">
              <button
                type="button"
                role="radio"
                aria-checked={reportKind === "cashout"}
                className={reportKind === "cashout" ? "active" : ""}
                onClick={() => setReportKind("cashout")}
                disabled={busy}
              >
                Cashout recon
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={reportKind === "summary"}
                className={reportKind === "summary" ? "active" : ""}
                onClick={() => setReportKind("summary")}
                disabled={busy}
              >
                Summary (as-of)
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={reportKind === "status_update"}
                className={reportKind === "status_update" ? "active" : ""}
                onClick={() => setReportKind("status_update")}
                disabled={busy}
              >
                Status update (full day)
              </button>
            </div>
          </div>
          <p className="pt-muted pt-small" style={{ marginTop: "0.25rem" }}>
            Exactly one workbook per run. Matching and flags always run; Sheet1 carries the same
            exceptions on every kind. Summary is midnight→generation time; Status update is the
            full business day. BluPay stays blank.
          </p>
          <div className="pt-row">
            <button className="pt-btn primary" onClick={run} disabled={busy || !runDate}>
              {busy ? "Reconciling…" : `Run ${runType} reconciliation`}
            </button>
            {!hasInterpay ? (
              <span className="pt-muted pt-small">No Interpay file staged for this date.</span>
            ) : null}
          </div>
          {msg ? (
            <Alert tone={msg.tone || (msg.ok ? (msg.running ? "info" : "ok") : "err")}>
              {msg.text}{" "}
              {msg.id ? (
                <Link to={`/reconciliation/runs/${msg.id}`}>Open run #{msg.id}</Link>
              ) : null}
              {msg.running ? (
                <>
                  {" "}
                  {msg.cancelling ? (
                    <span className="pt-muted">Stopping…</span>
                  ) : (
                    <button className="pt-btn small danger" type="button" onClick={() => stopRun(msg.id)}>
                      Stop
                    </button>
                  )}
                </>
              ) : null}
            </Alert>
          ) : null}
          {msg?.warnings?.length ? (
            <Alert tone="warn">
              <strong>Check the staged files</strong>
              <ul>
                {msg.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </Alert>
          ) : null}
        </Card>
      </div>

      <Card
        title={<><span className="pt-step-num">3</span>Runs</>}
        actions={<button className="pt-link small" onClick={loadRuns}>refresh</button>}
      >
        {runsErr ? <Alert tone="err">{runsErr}</Alert> : null}
        <DataTable
          rows={runs}
          empty="No reconciliation has been run yet."
          onRowClick={(r) => navigate(`/reconciliation/runs/${r.id}`)}
          columns={[
            { key: "id", label: "Run", render: (r) => <strong>#{r.id}</strong> },
            {
              key: "run_date",
              label: "Business date",
              render: (r) => (
                <span className="pt-row" style={{ gap: "0.4rem" }}>
                  {formatDate(r.run_date)}
                  <RunTypePill runType={r.run_type} />
                </span>
              ),
            },
            { key: "status", label: "Status", render: (r) => <StatusPill status={r.status} /> },
            { key: "flags", label: "Flags", render: (r) => <FlagPills flags={r.flags_summary} /> },
            { key: "files", label: "Files", render: (r) => r.files?.length ?? "–" },
            { key: "created_at", label: "Started", render: (r) => formatDateTime(r.created_at) },
            {
              key: "open",
              label: "",
              render: (r) => (
                <span className="pt-row" style={{ gap: "0.5rem" }}>
                  <Link className="pt-link small" to={`/reconciliation/runs/${r.id}`} onClick={(e) => e.stopPropagation()}>
                    open
                  </Link>
                  {RUN_ACTIVE.has(r.status) ? (
                    r.cancel_requested ? (
                      <span className="pt-muted pt-small">stopping…</span>
                    ) : (
                      <button
                        className="pt-link small danger"
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          stopRun(r.id);
                        }}
                      >
                        stop
                      </button>
                    )
                  ) : null}
                </span>
              ),
            },
          ]}
        />
      </Card>
    </Page>
  );
}
