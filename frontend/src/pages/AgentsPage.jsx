import React from "react";
import { agentQuery, agentSendEmail, downloadKnowledgeArtifact } from "../api/endpoints.js";
import DepartmentPicker from "../components/DepartmentPicker.jsx";
import {
  AnswerBlock,
  ArtifactCard,
  CitationsTable,
  Endpoint,
  Field,
  JsonPanel,
  useAsync,
} from "../components/ui.jsx";

export default function AgentsPage({ auth }) {
  const [department, setDepartment] = React.useState(auth?.identity?.department || "finance");
  const [query, setQuery] = React.useState("What cashout mismatches do we usually see on GHIPSS?");
  const ask = useAsync();
  const email = useAsync();
  const answer = ask.result?.ok ? ask.result.data : null;

  return (
    <div>
      <div className="page-head">
        <h2>Department agents</h2>
        <p>
          Finance / RA keep specialized agents; other departments route to the RAG agent.
          Requires department match + <span className="inline-code">{"{department}.read"}</span>.
        </p>
      </div>
      <div className="grid-2">
        <div className="card">
          <h2>
            Query <Endpoint method="POST" path="/agents/{department}/query" />
          </h2>
          <DepartmentPicker auth={auth} value={department} onChange={setDepartment} />
          <Field label="query">
            <textarea value={query} onChange={(e) => setQuery(e.target.value)} />
          </Field>
          <button
            className="btn"
            disabled={ask.busy}
            onClick={() => ask.run(() => agentQuery(department, query))}
          >
            Send
          </button>
          {answer ? (
            <div style={{ marginTop: "0.75rem" }}>
              <div className="row" style={{ marginBottom: "0.5rem" }}>
                <span className="badge">model: {answer.model}</span>
                <span className="badge">stop: {answer.stop_reason}</span>
                <span className="badge">{answer.claude_mocked ? "mock Claude" : "live Claude"}</span>
              </div>
              <AnswerBlock response={answer.response} stopReason={answer.stop_reason} />
              <ArtifactCard
                artifact={answer.artifact}
                onDownload={(a) => downloadKnowledgeArtifact(department, a.s3_path, a.filename)}
              />
              <h3 style={{ marginTop: "0.75rem" }}>Citations</h3>
              <CitationsTable citations={answer.citations} />
            </div>
          ) : null}
          <JsonPanel result={ask.result} />
        </div>
        <div className="card">
          <h2>
            send_email stub{" "}
            <Endpoint method="POST" path="/agents/{department}/actions/send_email" />
          </h2>
          <p className="note">
            Requires <span className="inline-code">{"{department}.send_email"}</span> (seeded only
            for finance / revenue_assurance Manager roles). Sends nothing; returns{" "}
            <span className="inline-code">status: accepted</span>.
          </p>
          <button
            className="btn"
            disabled={email.busy}
            onClick={() => email.run(() => agentSendEmail(department))}
          >
            Trigger for "{department}"
          </button>
          <JsonPanel result={email.result} />
        </div>
      </div>
    </div>
  );
}
