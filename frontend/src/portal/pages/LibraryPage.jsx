import React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { knowledgeSearch } from "../../api/endpoints.js";
import { getKnowledgeDoc, listKnowledgeDocs, formatBytes } from "../../api/console.js";
import { useAuth } from "../auth.jsx";
import { cleanSnippet, departmentLabel, formatDate, prettySource } from "../brand.js";
import { Alert, Card, EmptyState, Markdown, Page } from "../components.jsx";

export default function LibraryPage() {
  const { department } = useAuth();
  const { docName } = useParams();
  const navigate = useNavigate();

  const [docs, setDocs] = React.useState(null);
  const [listErr, setListErr] = React.useState(null);
  const [doc, setDoc] = React.useState(null);
  const [docErr, setDocErr] = React.useState(null);

  const [q, setQ] = React.useState("");
  const [hits, setHits] = React.useState(null);
  const [searching, setSearching] = React.useState(false);
  const [searchErr, setSearchErr] = React.useState(null);

  React.useEffect(() => {
    listKnowledgeDocs(department).then((res) => {
      if (res.ok) setDocs(res.data.docs);
      else setListErr(res.error);
    });
  }, [department]);

  React.useEffect(() => {
    if (!docName) {
      setDoc(null);
      return;
    }
    setDoc(null);
    setDocErr(null);
    getKnowledgeDoc(department, docName).then((res) => {
      if (res.ok) setDoc(res.data);
      else setDocErr(res.error);
    });
  }, [department, docName]);

  const search = async (e) => {
    e?.preventDefault();
    const text = q.trim();
    if (!text) return;
    setSearching(true);
    setSearchErr(null);
    const res = await knowledgeSearch(department, text, 6);
    setSearching(false);
    if (res.ok) setHits(res.data.results || []);
    else setSearchErr(res.error);
  };

  const deptName = departmentLabel(department);

  return (
    <Page
      title="Knowledge library"
      subtitle={`The approved ${deptName} documents the assistant answers from.`}
      actions={
        <form onSubmit={search} className="pt-row">
          <input
            className="pt-input"
            style={{ margin: 0, width: 320 }}
            placeholder="Find a passage, e.g. “approval limits”"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <button className="pt-btn" disabled={searching || !q.trim()}>
            {searching ? "Searching…" : "Search"}
          </button>
          {hits ? (
            <button
              type="button"
              className="pt-link small"
              onClick={() => {
                setHits(null);
                setQ("");
              }}
            >
              clear
            </button>
          ) : null}
        </form>
      }
    >
      {searchErr ? <Alert tone="err">{searchErr}</Alert> : null}
      {hits ? (
        <Card title={`Passages matching “${q}”`}>
          {Array.isArray(hits) && hits.length ? (
            hits.map((h, i) => {
              const src = h.filename || "document";
              const file = (docs || []).find((d) => d.name === src || src.endsWith(d.name)) || null;
              return (
                <div key={i} className="pt-search-hit">
                  {file ? (
                    <Link to={`/library/${encodeURIComponent(file.name)}`}>{file.title}</Link>
                  ) : (
                    <strong>{prettySource(src)}</strong>
                  )}
                  <p>{cleanSnippet(h.content)}</p>
                </div>
              );
            })
          ) : (
            <EmptyState>No passages matched. Try different words.</EmptyState>
          )}
        </Card>
      ) : null}

      <div className="pt-library">
        <aside>
          {listErr ? <Alert tone="err">{listErr}</Alert> : null}
          {docs === null && !listErr ? <p className="pt-muted">Loading documents…</p> : null}
          {docs?.length === 0 ? (
            <EmptyState title="No documents yet">
              Documents added to the {deptName} library will appear here.
            </EmptyState>
          ) : null}
          <div className="pt-doclist">
            {(docs || []).map((d) => (
              <Link
                key={d.name}
                to={`/library/${encodeURIComponent(d.name)}`}
                className={`pt-doc${d.name === docName ? " active" : ""}`}
              >
                <span>{d.title}</span>
                <small>
                  Updated {formatDate(d.mtime)} · {formatBytes(d.size)}
                </small>
              </Link>
            ))}
          </div>
        </aside>
        <div>
          {!docName ? (
            <div className="pt-reader">
              <EmptyState title={`${docs?.length ?? 0} documents in the ${deptName} library`}>
                Select a document on the left to read it, or search for a passage above. Every
                answer the assistant gives is drawn from these documents.
              </EmptyState>
            </div>
          ) : docErr ? (
            <Alert tone="err">{docErr}</Alert>
          ) : !doc ? (
            <div className="pt-reader">
              <p className="pt-muted">Loading…</p>
            </div>
          ) : (
            <article className="pt-reader">
              <div className="pt-reader-head">
                <div>
                  <div className="pt-muted pt-small">{deptName} · {doc.name}</div>
                </div>
                <button
                  className="pt-btn primary"
                  onClick={() =>
                    navigate(
                      `/assistant?doc=${encodeURIComponent(doc.name)}&title=${encodeURIComponent(doc.title)}`,
                    )
                  }
                >
                  Ask the assistant about this document
                </button>
              </div>
              <Markdown source={doc.content} />
            </article>
          )}
        </div>
      </div>
    </Page>
  );
}
