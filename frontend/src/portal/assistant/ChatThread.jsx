import React from "react";
import { downloadKnowledgeArtifact } from "../../api/endpoints.js";
import { FileCard, Markdown, Pill } from "../components.jsx";
import { cleanSnippet, prettySource } from "../brand.js";

// catalog = Knowledge title inventory — grounded, not a refusal
const REFUSALS = new Set(["out_of_scope", "no_context"]);

const KIND_TITLE = { pdf: "Your PDF report is ready", docx: "Your Word document is ready" };

function sourcePlace(c) {
  const bits = [];
  if (c.page != null) bits.push(`p. ${c.page}`);
  if (c.section) bits.push(c.section);
  return bits.length ? bits.join(" · ") : null;
}

function Sources({ citations }) {
  if (!citations?.length) return null;
  return (
    <details className="ws-sources">
      <summary>Sources ({citations.length})</summary>
      <ol>
        {citations.map((c, i) => (
          <li key={i}>
            <span className="ws-source-name">{prettySource(c.source)}</span>
            {sourcePlace(c) ? <span className="ws-source-place">{sourcePlace(c)}</span> : null}
            {c.snippet ? <span>{cleanSnippet(c.snippet)}</span> : null}
          </li>
        ))}
      </ol>
    </details>
  );
}

/** Mock-mode answer: present the retrieved passages instead of the placeholder text. */
function GroundedAnswer({ citations, artifactKind }) {
  const shown = (citations || []).slice(0, 3);
  return (
    <div className="ws-grounded">
      <div className="ws-grounded-lead">
        {artifactKind
          ? "The report below was compiled from these passages in your department's policies:"
          : "Based on your department's policies:"}
      </div>
      {shown.map((c, i) => (
        <div key={i} className="ws-passage">
          <span className="ws-passage-src">{prettySource(c.source)}</span>
          {cleanSnippet(c.snippet)}
        </div>
      ))}
    </div>
  );
}

function AssistantMessage({ msg, department, onRetry, pending }) {
  const meta = msg.meta || {};
  const refusal = REFUSALS.has(meta.stop_reason);
  const hasArtifact = !!meta.artifact && meta.output_kind && meta.output_kind !== "text";
  // Data answers (flag listings from the run itself) are rendered as-is; the
  // mock-mode policy swap only applies when Claude mock wrote the answer.
  // Ollama answers set claude_mocked=false so the real text is shown.
  const isData = meta.answer_kind === "data";
  const useGrounded = !isData && meta.claude_mocked && !refusal && meta.citations?.length;

  return (
    <div className={`ws-msg assistant${refusal ? " refusal" : ""}${meta.error ? " error" : ""}`}>
      <div className="ws-avatar">E</div>
      <div className="ws-bubble">
        {meta.error ? (
          <>
            <div className="ws-msg-title">Something went wrong</div>
            <div>
              {meta.status === 403
                ? "You do not have access to this information."
                : meta.status === 0
                  ? "The service could not be reached. Your question was kept — retry when the connection is back."
                  : meta.error}
            </div>
            {onRetry && meta.status !== 403 ? (
              <div className="ws-retry">
                <button type="button" className="pt-btn small" disabled={pending} onClick={() => onRetry(msg)}>
                  Retry
                </button>
                <span className="pt-muted pt-small">Re-sends the same question — no need to retype it.</span>
              </div>
            ) : null}
          </>
        ) : (
          <>
            {refusal ? (
              <div className="ws-msg-title">
                {meta.stop_reason === "out_of_scope"
                  ? "That is outside what I can answer for your department"
                  : "I could not find anything relevant in your department's documents"}
              </div>
            ) : null}
            {hasArtifact ? <div className="ws-msg-title">{KIND_TITLE[meta.output_kind] || "Your report is ready"}</div> : null}
            {useGrounded ? (
              <GroundedAnswer citations={meta.citations} artifactKind={hasArtifact ? meta.output_kind : null} />
            ) : refusal ? (
              <div className="ws-text">
                {meta.stop_reason === "out_of_scope"
                  ? "Try rephrasing your question around your department's policies and procedures, or check the Knowledge library to see which topics are covered."
                  : "The assistant only answers from approved documents. Try a different wording, or browse the Knowledge library."}
              </div>
            ) : isData || meta.stop_reason === "catalog" ? (
              <div className={isData ? "ws-data" : "ws-text"}>
                <Markdown source={msg.text} />
              </div>
            ) : (
              <div className="ws-text">{msg.text}</div>
            )}
            {meta.flag_types?.length ? (
              <div className="ws-pills">
                {meta.flag_types.map((f) => (
                  <Pill key={f} tone="warn">
                    {f.replace(/_/g, " ").toLowerCase()}
                  </Pill>
                ))}
                {isData ? (
                  <Pill tone="muted">from this run's flag records</Pill>
                ) : typeof meta.policy_hits === "number" ? (
                  <Pill tone="muted">{meta.policy_hits} policy passages consulted</Pill>
                ) : null}
              </div>
            ) : null}
            {hasArtifact ? (
              <div className="ws-file">
                <FileCard
                  kind={meta.output_kind}
                  title={meta.output_kind === "pdf" ? "PDF report" : "Word document"}
                  name={meta.artifact.filename}
                  onDownload={() =>
                    downloadKnowledgeArtifact(department, meta.artifact.s3_path, meta.artifact.filename)
                  }
                />
              </div>
            ) : null}
            {!useGrounded ? <Sources citations={meta.citations} /> : null}
          </>
        )}
        <div className="ws-meta">
          {meta.model ? <span className="ws-model">{meta.model}</span> : null}
          {meta.model ? " · " : null}
          {new Date(msg.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
        </div>
      </div>
    </div>
  );
}

const SUGGESTIONS = {
  run: [
    "Which transactions showed up as duplicated?",
    "Why do we have these flags and what does policy say to do about them?",
    "Summarise the unmatched transactions for this run as a PDF report",
  ],
  doc: [
    "Summarise this document in plain language",
    "What are the key requirements I must follow?",
    "Give me a one-page PDF briefing on this document",
  ],
  default: [
    "What are the key policies I should know?",
    "Summarise our main procedures as a PDF report",
    "Write a Word document explaining the approval process",
  ],
};

export default function ChatThread({ conversation, department, departmentName, userName, pending, onSuggest, onRetry }) {
  const endRef = React.useRef(null);
  React.useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [conversation?.messages.length, pending]);

  if (!conversation) return null;
  const empty = conversation.messages.length === 0;
  const ctx = conversation.context?.type || "default";

  return (
    <div className="ws-thread">
      {empty ? (
        <div className="ws-empty">
          <h2>
            {ctx === "run"
              ? `Discussing reconciliation run #${conversation.context.runId}`
              : ctx === "doc"
                ? `Ask about “${conversation.context.title}”`
                : `How can I help${userName ? `, ${userName}` : ""}?`}
          </h2>
          <p>
            Answers come from the approved {departmentName} documents. Ask for a report "as a PDF"
            or "as a Word document" to receive a downloadable file.
          </p>
          <div className="ws-suggest">
            {(SUGGESTIONS[ctx] || SUGGESTIONS.default).map((s) => (
              <button type="button" key={s} className="ws-suggest-item" onClick={() => onSuggest?.(s)}>
                {s}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      {conversation.messages.map((m) =>
        m.role === "user" ? (
          <div className="ws-msg user" key={m.id}>
            <div className="ws-bubble ws-text">{m.text}</div>
          </div>
        ) : (
          <AssistantMessage key={m.id} msg={m} department={department} onRetry={onRetry} pending={pending} />
        ),
      )}
      {pending ? (
        <div className="ws-msg assistant">
          <div className="ws-avatar">E</div>
          <div className="ws-bubble typing">
            <span />
            <span />
            <span />
          </div>
        </div>
      ) : null}
      <div ref={endRef} />
    </div>
  );
}
