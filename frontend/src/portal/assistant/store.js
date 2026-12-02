/**
 * Assistant conversation helpers. Conversations live on the server
 * (`/assistant/conversations`); this module only maps the API shape to what
 * ChatThread / Composer render:
 *
 *   { id, title, createdAt, context, messages: [...] }
 *   context: null | { type: "run", runId, runDate } | { type: "doc", name, title }
 *   message: { id, role: "user" | "assistant", text, at, status, retryId, meta }
 */

export function newId() {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function titleFrom(text) {
  const t = text.trim().replace(/\s+/g, " ");
  return t.length > 48 ? `${t.slice(0, 45)}…` : t || "New conversation";
}

/** Placeholder shown before the first message creates a server conversation. */
export function emptyConversation(context = null) {
  return { id: null, title: "New conversation", createdAt: new Date().toISOString(), context, messages: [] };
}

export function contextFromApi(ctx) {
  if (!ctx) return null;
  if (ctx.type === "run") return { type: "run", runId: ctx.run_id, runDate: ctx.run_date || "" };
  return { type: "doc", name: ctx.name, title: ctx.title || ctx.name };
}

export function contextToApi(ctx) {
  if (!ctx) return null;
  if (ctx.type === "run") return { type: "run", run_id: ctx.runId };
  return { type: "doc", name: ctx.name, title: ctx.title };
}

export function messageFromApi(m) {
  if (m.role === "user") {
    return { id: m.id, role: "user", text: m.content, at: m.created_at };
  }
  if (m.status === "failed") {
    return {
      id: m.id,
      role: "assistant",
      text: "",
      at: m.created_at,
      status: "failed",
      retryId: m.reply_to_id,
      meta: { error: m.error || "The assistant could not answer.", status: 502 },
    };
  }
  return {
    id: m.id,
    role: "assistant",
    text: m.content,
    at: m.created_at,
    status: "completed",
    retryId: m.reply_to_id,
    meta: { answer_kind: "policy", ...(m.response || {}) },
  };
}

export function conversationFromApi(c) {
  return {
    id: c.id,
    title: c.title,
    createdAt: c.created_at,
    updatedAt: c.updated_at,
    context: contextFromApi(c.context),
    messages: (c.messages || []).map(messageFromApi),
    messageCount: c.message_count,
  };
}
