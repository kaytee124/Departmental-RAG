import React from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  assistantCreateConversation,
  assistantDeleteConversation,
  assistantGetConversation,
  assistantListConversations,
  assistantRetryMessage,
  assistantSendMessage,
  assistantUpdateConversation,
} from "../../api/endpoints.js";
import { useAuth } from "../auth.jsx";
import { departmentLabel, firstName } from "../brand.js";
import { addReport } from "../reportsStore.js";
import ChatThread from "../assistant/ChatThread.jsx";
import Composer from "../assistant/Composer.jsx";
import {
  contextToApi,
  conversationFromApi,
  emptyConversation,
  messageFromApi,
  newId,
  titleFrom,
} from "../assistant/store.js";

/**
 * Assistant on server-side conversations (`/assistant/conversations`).
 *
 * Every question is `POST .../messages`; a reply that failed (model, RAG or
 * network) shows a Retry button that calls `POST .../messages/{id}/retry`, so
 * the user never retypes the prompt. Conversations are listed from the server
 * and shared with the real frontend.
 */
export default function AssistantPage() {
  const { user, department } = useAuth();
  const { conversationId } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();

  const [list, setList] = React.useState([]);
  const [active, setActive] = React.useState(null); // conversationFromApi(...) or null
  const [missing, setMissing] = React.useState(false);
  const [pendingContext, setPendingContext] = React.useState(null); // before first message
  const [pending, setPending] = React.useState(false);
  const [draft, setDraftState] = React.useState(null);
  const [llm, setLlm] = React.useState("ollama");
  const setDraft = (text) => setDraftState({ text, n: Date.now() });

  const refreshList = React.useCallback(async () => {
    const res = await assistantListConversations();
    if (res.ok) setList(res.data.map(conversationFromApi));
  }, []);

  React.useEffect(() => {
    refreshList();
  }, [refreshList]);

  const activeRef = React.useRef(null);
  activeRef.current = active;

  // Load the conversation in the URL (unless we already hold it, e.g. right after
  // the first message created it — a refetch would hide the optimistic bubble).
  React.useEffect(() => {
    if (!conversationId) {
      setActive(null);
      setMissing(false);
      return;
    }
    if (activeRef.current && String(activeRef.current.id) === String(conversationId)) return;
    let cancelled = false;
    assistantGetConversation(conversationId).then((res) => {
      if (cancelled) return;
      if (res.ok) {
        setActive(conversationFromApi(res.data));
        setMissing(false);
      } else if (res.status === 404) {
        setMissing(true);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [conversationId]);

  React.useEffect(() => {
    if (missing) navigate("/assistant", { replace: true });
  }, [missing, navigate]);

  // Entry via query string: /assistant?run=3&runDate=…  or ?doc=name&title=…  (+ ?ask=… / ?explain=pdf)
  React.useEffect(() => {
    if (conversationId) return;
    const run = params.get("run");
    const doc = params.get("doc");
    if (!run && !doc) {
      const ask = params.get("ask");
      if (ask) {
        setDraft(ask);
        navigate("/assistant", { replace: true });
      }
      return;
    }
    const wanted = run
      ? { type: "run", runId: Number(run), runDate: params.get("runDate") || "" }
      : { type: "doc", name: doc, title: params.get("title") || doc };
    const deferred = { ask: params.get("ask") || "", explain: params.get("explain") || "" };

    (async () => {
      const existing = await assistantListConversations();
      let conv =
        existing.ok &&
        existing.data
          .map(conversationFromApi)
          .find((c) =>
            run
              ? c.context?.type === "run" && c.context.runId === wanted.runId
              : c.context?.type === "doc" && c.context.name === wanted.name,
          );
      if (!conv) {
        const created = await assistantCreateConversation(contextToApi(wanted));
        if (!created.ok) {
          // e.g. 403 for a non-RA user opening a run link: fall back to a plain chat.
          setPendingContext(null);
          navigate("/assistant", { replace: true });
          return;
        }
        conv = conversationFromApi(created.data);
        refreshList();
      }
      navigate(`/assistant/${conv.id}`, { replace: true, state: deferred });
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId, params]);

  const applyExchange = (data) => {
    const conv = conversationFromApi(data.conversation);
    setActive((prev) => {
      const base = prev && prev.id === conv.id ? prev : { ...conv, messages: [] };
      // Replace any optimistic/local copies of this exchange, then append the server's.
      const keep = base.messages.filter(
        (m) => !m.local && m.id !== data.user_message.id && m.retryId !== data.user_message.id,
      );
      return {
        ...base,
        title: conv.title,
        messages: [...keep, messageFromApi(data.user_message), messageFromApi(data.assistant_message)],
      };
    });
    refreshList();
    return conv;
  };

  const recordArtifact = (conv, reply) => {
    const meta = reply.response || {};
    if (!meta.artifact || !meta.output_kind || meta.output_kind === "text") return;
    addReport(user, {
      kind: meta.output_kind,
      title: conv.context?.type === "run" ? `Run #${conv.context.runId} explanation` : titleFrom(conv.title),
      filename: meta.artifact.filename,
      source: conv.context?.type === "run" ? "reconciliation" : "assistant",
      department,
      s3_path: meta.artifact.s3_path,
      conversationId: conv.id,
      runId: conv.context?.type === "run" ? conv.context.runId : undefined,
    });
  };

  /** Show a failed local reply (request never reached the server) with a resend hook. */
  const localFailure = (userText, body, res) => {
    setActive((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        messages: [
          ...prev.messages,
          {
            id: newId(),
            role: "assistant",
            text: "",
            at: new Date().toISOString(),
            status: "failed",
            local: true,
            resend: body,
            meta: { error: res.error, status: res.status },
          },
        ],
      };
    });
  };

  const ask = async (conv, body, userText) => {
    setPending(true);
    const res = await assistantSendMessage(conv.id, body);
    setPending(false);
    if (res.ok) {
      const updated = applyExchange(res.data);
      recordArtifact(updated, res.data.assistant_message);
      return;
    }
    if (res.status === 0) {
      // Network dropped: the server may still have stored the question. Reload and,
      // if it is there without a completed reply, Retry will use the server copy.
      const reload = await assistantGetConversation(conv.id);
      if (reload.ok) {
        const fresh = conversationFromApi(reload.data);
        const last = fresh.messages[fresh.messages.length - 1];
        if (last?.role === "user" && last.text === userText) {
          fresh.messages.push({
            id: newId(),
            role: "assistant",
            text: "",
            at: new Date().toISOString(),
            status: "failed",
            local: true,
            retryId: last.id,
            meta: { error: res.error, status: 0 },
          });
          setActive(fresh);
          return;
        }
        setActive(fresh);
      }
    }
    localFailure(userText, body, res);
  };

  const send = async (text, opts = {}) => {
    const chosenLlm = opts.llm || llm;
    let conv = active;
    if (!conv) {
      const created = await assistantCreateConversation(contextToApi(pendingContext));
      if (!created.ok) {
        setActive({ ...emptyConversation(pendingContext), id: null });
        localFailure(text, { query: text, llm: chosenLlm, top_k: 8 }, created);
        return;
      }
      conv = conversationFromApi(created.data);
      setActive(conv);
      setPendingContext(null);
      navigate(`/assistant/${conv.id}`, { replace: true });
    }
    // Optimistic user bubble while the answer is produced.
    setActive((prev) =>
      prev && prev.id === conv.id
        ? {
            ...prev,
            messages: [
              ...prev.messages,
              { id: newId(), role: "user", text, at: new Date().toISOString(), local: true },
            ],
          }
        : prev,
    );
    await ask(conv, { query: text, top_k: 8, sample_per_type: 5, llm: chosenLlm }, text);
  };

  const explain = async (outputKind) => {
    const conv = active;
    if (!conv || conv.context?.type !== "run") return;
    const text = `Explain all flags in run #${conv.context.runId}${
      outputKind !== "text" ? ` as a ${outputKind === "docx" ? "Word" : "PDF"} report` : ""
    }`;
    setActive((prev) => ({
      ...prev,
      messages: [...prev.messages, { id: newId(), role: "user", text, at: new Date().toISOString(), local: true }],
    }));
    await ask(conv, { mode: "explain", output_kind: outputKind, sample_per_type: 5 }, text);
  };

  /** Retry a failed reply: server-side retry when the question was stored, else resend. */
  const retry = async (msg) => {
    const conv = active;
    if (!conv) return;
    if (msg.retryId) {
      setActive((prev) => ({ ...prev, messages: prev.messages.filter((m) => m.id !== msg.id) }));
      setPending(true);
      const res = await assistantRetryMessage(conv.id, msg.retryId);
      setPending(false);
      if (res.ok) {
        const updated = applyExchange(res.data);
        recordArtifact(updated, res.data.assistant_message);
      } else {
        setActive((prev) => ({ ...prev, messages: [...prev.messages, { ...msg, meta: { error: res.error, status: res.status } }] }));
      }
      return;
    }
    if (msg.resend) {
      setActive((prev) => ({ ...prev, messages: prev.messages.filter((m) => m.id !== msg.id) }));
      const userText = msg.resend.query || `Explain all flags in run #${conv.context?.runId}`;
      if (!conv.id) {
        await send(userText);
        return;
      }
      await ask(conv, msg.resend, userText);
    }
  };

  // Deferred actions passed via navigation state (from Run detail / Library)
  React.useEffect(() => {
    const st = location.state;
    if (!active || !st) return;
    if (st.explain) {
      navigate(location.pathname, { replace: true, state: null });
      explain(st.explain);
    } else if (st.ask) {
      setDraft(st.ask);
      navigate(location.pathname, { replace: true, state: null });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.id, location.state]);

  const clearContext = async () => {
    if (!active) {
      setPendingContext(null);
      return;
    }
    const res = await assistantUpdateConversation(active.id, { clear_context: true });
    if (res.ok) {
      setActive((prev) => ({ ...prev, context: null }));
      refreshList();
    }
  };

  const remove = async (id) => {
    const res = await assistantDeleteConversation(id);
    if (!res.ok && res.status !== 404) return;
    setList((prev) => prev.filter((c) => c.id !== id));
    if (String(id) === String(conversationId)) navigate("/assistant", { replace: true });
  };

  const shown = active || emptyConversation(pendingContext);

  return (
    <div className="pt-assistant">
      <aside className="pt-convs">
        <Link className="pt-btn primary wide" to="/assistant">
          + New conversation
        </Link>
        <div className="pt-convs-label">Conversations</div>
        {list.length === 0 ? (
          <div className="pt-muted pt-small" style={{ padding: "0.4rem 0.7rem" }}>
            No conversations yet.
          </div>
        ) : null}
        {list.map((c) => (
          <Link
            key={c.id}
            to={`/assistant/${c.id}`}
            className={`pt-conv${String(c.id) === String(conversationId) ? " active" : ""}`}
          >
            <span className="pt-conv-title">{c.title}</span>
            {c.context?.type === "run" ? <small>Reconciliation run #{c.context.runId}</small> : null}
            {c.context?.type === "doc" ? <small>Document</small> : null}
            <button
              className="pt-conv-del"
              title="Delete conversation"
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
                remove(c.id);
              }}
            >
              ×
            </button>
          </Link>
        ))}
      </aside>
      <section className="pt-chat">
        <ChatThread
          conversation={shown}
          department={department}
          departmentName={departmentLabel(department)}
          userName={firstName(user)}
          pending={pending}
          onSuggest={setDraft}
          onRetry={retry}
        />
        <Composer
          onSend={send}
          disabled={pending}
          context={shown.context}
          draft={draft}
          onClearContext={clearContext}
          onExplain={explain}
          llm={llm}
          onLlmChange={setLlm}
        />
      </section>
    </div>
  );
}
