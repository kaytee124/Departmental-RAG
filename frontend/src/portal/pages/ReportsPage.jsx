import React from "react";
import { Link } from "react-router-dom";
import { downloadKnowledgeArtifact, reconDownloadReport } from "../../api/endpoints.js";
import { useAuth } from "../auth.jsx";
import { formatDateTime } from "../brand.js";
import { Card, EmptyState, FileCard, Page } from "../components.jsx";
import { loadReports, onReportsChange, removeReport } from "../reportsStore.js";

export default function ReportsPage() {
  const { user } = useAuth();
  const [reports, setReports] = React.useState(() => loadReports(user));
  React.useEffect(() => onReportsChange(() => setReports(loadReports(user))), [user]);

  const download = (r) =>
    r.kind === "xlsx"
      ? reconDownloadReport(r.runId)
      : downloadKnowledgeArtifact(r.department, r.s3_path, r.filename);

  return (
    <Page
      title="My reports"
      subtitle="Every PDF, Word and Excel file you have generated, ready to download again."
    >
      {reports.length === 0 ? (
        <Card>
          <EmptyState title="No reports yet">
            Ask the assistant for something “as a PDF report” or “as a Word document”, or run a
            reconciliation, and the file will be kept here.
            <div style={{ marginTop: "0.9rem" }}>
              <Link className="pt-btn primary" to="/assistant">
                Open the assistant
              </Link>
            </div>
          </EmptyState>
        </Card>
      ) : (
        <Card>
          <div style={{ display: "grid", gap: "0.6rem" }}>
            {reports.map((r) => (
              <div key={r.id} className="pt-row" style={{ alignItems: "stretch" }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <FileCard
                    kind={r.kind}
                    title={r.title}
                    name={r.filename}
                    onDownload={() => download(r)}
                    extra={
                      <>
                        {formatDateTime(r.createdAt)} ·{" "}
                        {r.source === "reconciliation" ? "Reconciliation" : "Assistant"}
                        {r.conversationId ? (
                          <>
                            {" · "}
                            <Link to={`/assistant/${r.conversationId}`}>open conversation</Link>
                          </>
                        ) : null}
                        {r.runId ? (
                          <>
                            {" · "}
                            <Link to={`/reconciliation/runs/${r.runId}`}>open run</Link>
                          </>
                        ) : null}
                      </>
                    }
                  />
                </div>
                <button
                  className="pt-btn small"
                  title="Remove from my reports"
                  onClick={() => removeReport(user, r.id)}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        </Card>
      )}
    </Page>
  );
}
