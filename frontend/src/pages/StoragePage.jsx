import React from "react";
import { SOURCE_FILENAME_HINTS, STORAGE_FOLDERS } from "../api/console.js";
import FileDropZone from "../components/FileDropZone.jsx";

export default function StoragePage() {
  return (
    <div>
      <div className="page-head">
        <h2>Storage (local stand-in for S3)</h2>
        <p>
          Files live under <span className="inline-code">frontend/uploads/</span> and are
          bind-mounted into the API container by{" "}
          <span className="inline-code">frontend/docker/compose.testconsole.yml</span>. Uploads go
          through the Vite dev server, not the backend.
        </p>
      </div>
      <div className="card">
        <h2>Filename → source mapping (RECON_FILENAME_PATTERNS)</h2>
        <p className="note">
          Case-insensitive substring match, longest match wins. The business date is parsed from
          the name (<span className="inline-code">10_08_2026</span>,{" "}
          <span className="inline-code">2026-08-10</span>,{" "}
          <span className="inline-code">10.08.2026</span>, <span className="inline-code">20260810</span>)
          or falls back to the file's modified time. A run needs at least the Interpay file.
        </p>
        <table className="data">
          <thead>
            <tr>
              <th>filename contains</th>
              <th>source_key</th>
            </tr>
          </thead>
          <tbody>
            {SOURCE_FILENAME_HINTS.map(([pat, key]) => (
              <tr key={key}>
                <td className="mono">{pat}</td>
                <td>{key}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {STORAGE_FOLDERS.map((f) => (
        <div className="card" key={f.key}>
          <h2>
            {f.label} <span className="inline-code">{f.container}</span>
          </h2>
          <p className="note">{f.hint}</p>
          <FileDropZone folder={f.key} title={f.label} writable={f.writable} compact />
        </div>
      ))}
    </div>
  );
}
