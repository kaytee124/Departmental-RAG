import React from "react";
import { deleteFile, formatBytes, listFiles, uploadMany } from "../api/console.js";

function isJunkName(name) {
  return !name || name.startsWith(".") || /^(desktop\.ini|thumbs\.db)$/i.test(name);
}

function readAllEntries(reader) {
  return new Promise((resolve, reject) => {
    const out = [];
    const step = () =>
      reader.readEntries((batch) => {
        if (!batch.length) return resolve(out);
        out.push(...batch);
        step();
      }, reject);
    step();
  });
}

const entryToFile = (entry) => new Promise((resolve, reject) => entry.file(resolve, reject));

/**
 * Resolve a drop into `{ files, folderName }`. A dropped folder contributes its
 * direct children (one level, matching what the backend scans) and its name.
 * `webkitGetAsEntry` must be read synchronously before the first await.
 */
async function filesFromDrop(dataTransfer) {
  const entries = Array.from(dataTransfer.items || [])
    .map((item) => (typeof item.webkitGetAsEntry === "function" ? item.webkitGetAsEntry() : null))
    .filter(Boolean);
  if (!entries.length) return { files: Array.from(dataTransfer.files || []), folderName: "" };
  const files = [];
  let folderName = "";
  for (const entry of entries) {
    if (entry.isDirectory) {
      if (!folderName) folderName = entry.name;
      const children = await readAllEntries(entry.createReader());
      for (const child of children) {
        if (child.isFile && !isJunkName(child.name)) files.push(await entryToFile(child));
      }
    } else if (entry.isFile && !isJunkName(entry.name)) {
      files.push(await entryToFile(entry));
    }
  }
  return { files, folderName };
}

/** Folder picker (`webkitdirectory`): keep direct children only; folder = first path segment. */
function filesFromDirectoryInput(fileList) {
  const files = [];
  let folderName = "";
  for (const f of Array.from(fileList || [])) {
    const parts = (f.webkitRelativePath || f.name).split("/");
    if (parts.length === 2 && !isJunkName(parts[1])) {
      folderName = folderName || parts[0];
      files.push(f);
    } else if (parts.length === 1 && !isJunkName(parts[0])) {
      files.push(f);
    }
  }
  return { files, folderName };
}

/**
 * Drop-zone + file list for one dev-server storage folder.
 * Props: folder (key), title, compact (hide header), onChange(files) callback after upload/delete.
 *
 * Pick mode: when `onPick(files, folderName)` is given, the zone only collects files
 * (single files, a dropped folder, or the "choose a folder" picker) and hands them to
 * the parent, which decides where to upload them. No listing, no upload hints.
 */
export default function FileDropZone({
  folder,
  title,
  writable = true,
  onChange,
  compact = false,
  onPick = null,
  pickLabel = "Drop the day's export files or folder here, or click to choose files",
}) {
  const [files, setFiles] = React.useState([]);
  const [error, setError] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  const [over, setOver] = React.useState(false);
  const [log, setLog] = React.useState([]);
  const inputRef = React.useRef(null);
  const dirInputRef = React.useRef(null);
  const pickMode = typeof onPick === "function";

  const reload = React.useCallback(async () => {
    if (pickMode) return;
    const res = await listFiles(folder);
    if (res.ok) {
      setFiles(res.data.files);
      setError(null);
      onChange?.(res.data.files);
    } else {
      setError(res.error);
    }
  }, [folder, onChange, pickMode]);

  React.useEffect(() => {
    reload();
  }, [reload]);

  const handleFiles = async (fileList) => {
    const arr = Array.from(fileList || []);
    if (!arr.length) return;
    if (pickMode) {
      onPick(arr, "");
      return;
    }
    setBusy(true);
    const results = await uploadMany(folder, arr);
    setLog(results);
    setBusy(false);
    reload();
  };

  const handleDrop = async (e) => {
    e.preventDefault();
    setOver(false);
    if (!pickMode) {
      handleFiles(e.dataTransfer.files);
      return;
    }
    try {
      const { files: picked, folderName } = await filesFromDrop(e.dataTransfer);
      if (picked.length) onPick(picked, folderName);
    } catch (exc) {
      setError(exc.message);
    }
  };

  const remove = async (relPath) => {
    const res = await deleteFile(folder, relPath);
    if (!res.ok) setError(res.error);
    reload();
  };

  return (
    <div className="dropzone-wrap">
      {!compact ? (
        <div className="row" style={{ justifyContent: "space-between" }}>
          <strong>{title || folder}</strong>
          <button className="btn small secondary" onClick={reload}>
            Refresh
          </button>
        </div>
      ) : null}
      {writable ? (
        <div
          className={`dropzone${over ? " over" : ""}${busy ? " busy" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={handleDrop}
          onClick={() => inputRef.current?.click()}
          role="button"
          tabIndex={0}
        >
          <input
            ref={inputRef}
            type="file"
            multiple
            style={{ display: "none" }}
            onChange={(e) => {
              handleFiles(e.target.files);
              e.target.value = "";
            }}
          />
          {pickMode ? (
            <input
              ref={dirInputRef}
              type="file"
              multiple
              webkitdirectory=""
              directory=""
              style={{ display: "none" }}
              onChange={(e) => {
                const { files: picked, folderName } = filesFromDirectoryInput(e.target.files);
                if (picked.length) onPick(picked, folderName);
                e.target.value = "";
              }}
            />
          ) : null}
          {busy ? "Uploading…" : pickMode ? pickLabel : "Drop files here or click to choose"}
          {pickMode ? (
            <small>
              or{" "}
              <button
                type="button"
                className="pt-link small"
                onClick={(e) => {
                  e.stopPropagation();
                  dirInputRef.current?.click();
                }}
              >
                choose a whole folder
              </button>
            </small>
          ) : (
            <small>
              Saved to <span className="inline-code">frontend/uploads/{folder}/</span>
            </small>
          )}
        </div>
      ) : null}
      {error ? <p className="note err">{error}</p> : null}
      {pickMode ? null : log.length ? (
        <div className="chips">
          {log.map((r) => (
            <span key={r.name} className={`chip ${r.ok ? "ok" : "err"}`}>
              {r.name}: {r.ok ? "saved" : r.error}
            </span>
          ))}
        </div>
      ) : null}
      {pickMode ? null : files.length ? (
        <table className="data">
          <thead>
            <tr>
              <th>file</th>
              <th>size</th>
              <th>modified</th>
              {writable ? <th /> : null}
            </tr>
          </thead>
          <tbody>
            {files.map((f) => (
              <tr key={f.relPath}>
                <td className="mono">{f.relPath}</td>
                <td>{formatBytes(f.size)}</td>
                <td>{new Date(f.mtime).toLocaleString()}</td>
                {writable ? (
                  <td>
                    <button className="btn small danger" onClick={() => remove(f.relPath)}>
                      delete
                    </button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="note">Folder is empty.</p>
      )}
    </div>
  );
}
