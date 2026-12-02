import React from "react";
import { downloadKnowledgeArtifact, knowledgeAsk, knowledgeSearch } from "../api/endpoints.js";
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

const SAMPLE_QUERIES = [
  "How many annual leave days do employees get?",
  "Summarise our leave policy as a PDF report",
  "Give me a Word document on the unmatched transaction handling policy",
  "What time is it in Ohio?",
  "What products is BD working on?",
];

export default function KnowledgePage({ auth }) {
  const [department, setDepartment] = React.useState(auth?.identity?.department || "hr");
  const [query, setQuery] = React.useState(SAMPLE_QUERIES[0]);
  const [topK, setTopK] = React.useState(8);
  const [llm, setLlm] = React.useState("ollama");
  const search = useAsync();
  const ask = useAsync();

  const hits = search.result?.ok ? search.result.data.results : [];
  const answer = ask.result?.ok ? ask.result.data : null;

  return (
    <div>
      <div className="page-head">
        <h2>Knowledge — Search / Ask</h2>
        <p>
          Department must be active with <span className="inline-code">rag_enabled</span> (else
          404) and match your token (else 403). Needs{" "}
          <span className="inline-code">{"{department}.read"}</span>.
        </p>
      </div>
      <div className="card">
        <DepartmentPicker auth={auth} value={department} onChange={setDepartment} />
        <Field label="Query">
          <textarea value={query} onChange={(e) => setQuery(e.target.value)} />
        </Field>
        <div className="row">
          {SAMPLE_QUERIES.map((q) => (
            <button key={q} className="btn small secondary" onClick={() => setQuery(q)}>
              {q.length > 40 ? `${q.slice(0, 40)}…` : q}
            </button>
          ))}
        </div>
        <div className="row" style={{ marginTop: "0.5rem" }}>
          <Field label="top_k (1–50)">
            <input
              type="number"
              min={1}
              max={50}
              value={topK}
              onChange={(e) => setTopK(Number(e.target.value))}
            />
          </Field>
          <Field label="Ask model">
            <select value={llm} onChange={(e) => setLlm(e.target.value)}>
              <option value="ollama">Ollama (local)</option>
              <option value="claude">Claude</option>
            </select>
          </Field>
        </div>
        <div className="actions">
          <button
            className="btn"
            disabled={search.busy}
            onClick={() => search.run(() => knowledgeSearch(department, query, topK))}
          >
            Search (no LLM)
          </button>
          <button
            className="btn"
            disabled={ask.busy}
            onClick={() => ask.run(() => knowledgeAsk(department, query, topK, llm))}
          >
            Ask
          </button>
        </div>
        <p className="note">
          Retrieval uses MiniLM; Ask writes with Ollama by default or Claude when selected.
          Output format is inferred from wording: "as a PDF report" → pdf, "Word document" →
          docx, otherwise text. Refusals never produce a file.
        </p>
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>
            Search <Endpoint method="POST" path="/knowledge/{department}/search" />
          </h2>
          {search.result?.ok ? (
            hits.length ? (
              <table className="data">
                <thead>
                  <tr>
                    <th>score</th>
                    <th>filename</th>
                    <th>content</th>
                  </tr>
                </thead>
                <tbody>
                  {hits.map((h) => (
                    <tr key={h.chunk_id}>
                      <td>{h.score.toFixed(3)}</td>
                      <td>
                        {h.filename}
                        {h.section ? <div className="note">{h.section}</div> : null}
                      </td>
                      <td>{h.content}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="note warn">In scope but no relevant passages (empty results).</p>
            )
          ) : null}
          <JsonPanel result={search.result} />
        </div>
        <div className="card">
          <h2>
            Ask <Endpoint method="POST" path="/knowledge/{department}/ask" />
          </h2>
          {answer ? (
            <>
              <div className="row" style={{ marginBottom: "0.5rem" }}>
                <span className="badge info">output_kind: {answer.output_kind}</span>
                <span className="badge">model: {answer.model}</span>
                <span className="badge">stop: {answer.stop_reason}</span>
                <span className="badge">{answer.claude_mocked ? "mock Claude" : "live Claude"}</span>
              </div>
              <AnswerBlock response={answer.response} stopReason={answer.stop_reason} />
              <ArtifactCard
                artifact={answer.artifact}
                label={answer.output_kind?.toUpperCase()}
                onDownload={(a) => downloadKnowledgeArtifact(department, a.s3_path, a.filename)}
              />
              <h3 style={{ marginTop: "0.75rem" }}>Citations</h3>
              <CitationsTable citations={answer.citations} />
            </>
          ) : null}
          <JsonPanel result={ask.result} />
        </div>
      </div>
    </div>
  );
}
