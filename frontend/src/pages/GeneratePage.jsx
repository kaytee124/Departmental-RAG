import React from "react";
import { downloadRelative, generateReport } from "../api/endpoints.js";
import DepartmentPicker from "../components/DepartmentPicker.jsx";
import FileDropZone from "../components/FileDropZone.jsx";
import { Endpoint, Field, JsonPanel, StatusBadge, useAsync } from "../components/ui.jsx";

export default function GeneratePage({ auth }) {
  const [department, setDepartment] = React.useState(
    auth?.identity?.department || "revenue_assurance",
  );
  const [runDate, setRunDate] = React.useState("");
  const gen = useAsync();
  const dl = useAsync();
  const out = gen.result?.ok ? gen.result.data : null;

  return (
    <div>
      <div className="page-head">
        <h2>Generate (frontend facade)</h2>
        <p>
          <span className="inline-code">revenue_assurance</span> → runs recon and returns an Excel
          download path; <span className="inline-code">finance</span> → 501; others → 404.
          Requires <span className="inline-code">{"{department}.generate_reports"}</span>.
        </p>
      </div>
      <div className="card">
        <h2>Staged source files (RECON_INCOMING_DIR)</h2>
        <p className="note">
          Uploaded via the dev server into <span className="inline-code">frontend/uploads/recon_incoming</span>,
          which the API container reads. Needs at least an Interpay export.
        </p>
        <FileDropZone folder="recon_incoming" title="recon_incoming" compact />
      </div>
      <div className="card">
        <h2>
          Generate <Endpoint method="POST" path="/departments/{department}/generate" />
        </h2>
        <DepartmentPicker auth={auth} value={department} onChange={setDepartment} />
        <Field
          label="run_date (optional, YYYY-MM-DD)"
          hint="RA: omit for the latest staged business date. 409 if nothing is staged in RECON_INCOMING_DIR."
        >
          <input type="date" value={runDate} onChange={(e) => setRunDate(e.target.value)} />
        </Field>
        <button
          className="btn"
          disabled={gen.busy}
          onClick={() => gen.run(() => generateReport(department, runDate || null))}
        >
          Generate
        </button>
        {out ? (
          <div className="artifact">
            <span className="badge info">run #{out.run_id}</span>
            <span className="badge">{out.status}</span>
            <span className="note">
              report_available: {String(out.report_available)}
            </span>
            {out.report_download_path ? (
              <>
                <span className="name">{out.report_download_path}</span>
                <button
                  className="btn small"
                  disabled={dl.busy}
                  onClick={() =>
                    dl.run(() =>
                      downloadRelative(out.report_download_path, `CASHOUT_RECON_run${out.run_id}.xlsx`),
                    )
                  }
                >
                  Download Excel
                </button>
                {dl.result ? <StatusBadge status={dl.result.status} /> : null}
                {dl.result?.error ? <span className="note err">{dl.result.error}</span> : null}
              </>
            ) : null}
          </div>
        ) : null}
        <JsonPanel result={gen.result} />
      </div>
    </div>
  );
}
