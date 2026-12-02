import React from "react";
import { Link } from "react-router-dom";
import { Pill } from "../components.jsx";

/**
 * Message composer. Props:
 *   onSend(text, { llm }), disabled, context, draft, onClearContext(), onExplain(outputKind),
 *   llm / onLlmChange — Ask model (ollama default, or claude)
 */
export default function Composer({
  onSend,
  disabled,
  context,
  draft,
  onClearContext,
  onExplain,
  llm = "ollama",
  onLlmChange,
}) {
  const [text, setText] = React.useState("");
  const [kind, setKind] = React.useState("text");
  const ref = React.useRef(null);

  React.useEffect(() => {
    if (draft?.text) {
      setText(draft.text);
      ref.current?.focus();
    }
  }, [draft]);

  const send = () => {
    const t = text.trim();
    if (!t || disabled) return;
    onSend(t, { llm });
    setText("");
  };

  return (
    <div className="ws-composer">
      {context?.type === "run" ? (
        <div className="ws-context-bar">
          <Pill tone="accent">
            Run #{context.runId}
            {context.runDate ? ` · ${context.runDate}` : ""}
          </Pill>
          <Link className="pt-link small" to={`/reconciliation/runs/${context.runId}`}>
            open run
          </Link>
          <span className="ws-context-hint">Questions are answered against this run's flags and the RA policies.</span>
          <select value={kind} onChange={(e) => setKind(e.target.value)} className="pt-select compact">
            <option value="text">Explain as text</option>
            <option value="pdf">Explain as PDF</option>
            <option value="docx">Explain as Word</option>
          </select>
          <button className="pt-btn small" disabled={disabled} onClick={() => onExplain?.(kind)}>
            Explain all flags
          </button>
          <button className="pt-link small" onClick={onClearContext}>
            leave run
          </button>
        </div>
      ) : context?.type === "doc" ? (
        <div className="ws-context-bar">
          <Pill tone="accent">Document: {context.title}</Pill>
          <Link className="pt-link small" to={`/library/${encodeURIComponent(context.name)}`}>
            open in library
          </Link>
          <button className="pt-link small" onClick={onClearContext}>
            clear
          </button>
        </div>
      ) : null}
      <div className="ws-composer-row">
        <select
          className="pt-select compact"
          value={llm}
          disabled={disabled}
          aria-label="Answer model"
          title="Which model writes the answer after documents are retrieved"
          onChange={(e) => onLlmChange?.(e.target.value)}
        >
          <option value="ollama">Ollama (local)</option>
          <option value="claude">Claude</option>
        </select>
        <textarea
          ref={ref}
          className="pt-textarea"
          rows={1}
          placeholder={
            context?.type === "run"
              ? "Ask about this run… e.g. “Why are there duplicates? Give me a PDF”"
              : "Ask a question… add “as a PDF report” or “as a Word document” to get a file"
          }
          value={text}
          disabled={disabled}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
        />
        <button className="pt-btn primary" onClick={send} disabled={disabled || !text.trim()}>
          Send
        </button>
      </div>
      <div className="ws-composer-hint">
        Enter to send · Shift+Enter for a new line · Model writes the answer from retrieved passages
      </div>
    </div>
  );
}
