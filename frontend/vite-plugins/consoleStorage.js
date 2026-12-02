/**
 * Dev-server-only file storage for the test console.
 *
 * Browsers cannot write to disk, so the Vite dev server exposes a tiny API that
 * reads/writes `frontend/uploads/<folder>`. Those folders are bind-mounted into
 * the api container (see docker/compose.testconsole.yml), so a file uploaded here
 * is immediately visible to the backend (RECON_INCOMING_DIR, MOCK_S3_ROOT, ...).
 *
 *   GET    /__console/files?folder=recon_incoming           -> [{ name, relPath, size, mtime }]
 *   POST   /__console/upload?folder=recon_incoming&name=f   -> raw body saved as <folder>/<name>
 *          (name may be "<batch>/<file>" for folders that allow one level of subfolders)
 *   DELETE /__console/files?folder=recon_incoming&name=f    -> remove file (or a whole batch folder)
 *
 * Read-only access to the department Knowledge folders (what the RAG index was built from),
 * used by the portal's Knowledge library:
 *
 *   GET /__console/knowledge?dept=hr                -> [{ name, title, size, mtime }]
 *   GET /__console/knowledge/file?dept=hr&name=x.md -> { name, title, content }
 *
 * Only whitelisted folders; names are sanitised and confined to the folder.
 */
import fs from "node:fs";
import path from "node:path";

const FOLDERS = {
  // Recon exports are staged per business date: recon_incoming/<DD.MM.YYYY>/<file>.
  recon_incoming: { recursive: true, writable: true, subdirs: true },
  recon_output: { recursive: false, writable: false },
  mock_s3: { recursive: true, writable: false },
};

const MAX_UPLOAD_BYTES = 100 * 1024 * 1024;

function sendJson(res, status, body) {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify(body));
}

function sanitiseName(name) {
  const base = path.basename(String(name || "")).replace(/[\x00-\x1f<>:"|?*\\/]/g, "_");
  return base && base !== "." && base !== ".." ? base : "";
}

/** "<batch>/<file>" -> ["<batch>", "<file>"] (each segment sanitised); "<file>" -> ["", "<file>"]. */
function splitUploadName(raw, allowSubdir) {
  const parts = String(raw || "")
    .replace(/\\/g, "/")
    .split("/")
    .filter(Boolean);
  if (!parts.length || parts.length > 2 || (parts.length === 2 && !allowSubdir)) return null;
  const file = sanitiseName(parts[parts.length - 1]);
  const dir = parts.length === 2 ? sanitiseName(parts[0]) : "";
  if (!file || (parts.length === 2 && !dir)) return null;
  return [dir, file];
}

function listDir(root, dir, recursive) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (recursive) out.push(...listDir(root, full, true));
      continue;
    }
    if (entry.name === ".gitkeep") continue;
    const stat = fs.statSync(full);
    out.push({
      name: entry.name,
      relPath: path.relative(root, full).split(path.sep).join("/"),
      size: stat.size,
      mtime: stat.mtime.toISOString(),
    });
  }
  return out.sort((a, b) => (a.mtime < b.mtime ? 1 : -1));
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on("data", (c) => {
      size += c.length;
      if (size > limit) {
        reject(new Error(`Upload exceeds ${limit} bytes`));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

const DEPT_KEY = /^[a-z][a-z0-9_]*$/;
const DOC_EXT = new Set([".md", ".txt", ".markdown"]);

function docTitle(filePath, name) {
  try {
    const head = fs.readFileSync(filePath, "utf8").slice(0, 4000);
    const m = /^#\s+(.+)$/m.exec(head);
    if (m) return m[1].trim();
  } catch {
    /* fall through */
  }
  return name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function knowledgeDir(knowledgeRoot, dept) {
  if (!DEPT_KEY.test(dept)) return null;
  const dir = path.join(knowledgeRoot, dept, "Knowledge");
  return fs.existsSync(dir) ? dir : null;
}

export default function consoleStoragePlugin({ uploadsDir, knowledgeRoot }) {
  for (const folder of Object.keys(FOLDERS)) {
    fs.mkdirSync(path.join(uploadsDir, folder), { recursive: true });
  }

  return {
    name: "ep-ai-console-storage",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        if (!req.url || !req.url.startsWith("/__console/")) return next();
        const url = new URL(req.url, "http://localhost");

        if (url.pathname.startsWith("/__console/knowledge")) {
          if (!knowledgeRoot) return sendJson(res, 404, { detail: "Knowledge root not configured" });
          const dept = url.searchParams.get("dept") || "";
          const dir = knowledgeDir(knowledgeRoot, dept);
          if (!dir) return sendJson(res, 404, { detail: `No knowledge folder for ${dept}` });
          try {
            if (url.pathname === "/__console/knowledge" && req.method === "GET") {
              const docs = fs
                .readdirSync(dir, { withFileTypes: true })
                .filter((e) => e.isFile() && DOC_EXT.has(path.extname(e.name).toLowerCase()))
                .map((e) => {
                  const full = path.join(dir, e.name);
                  const stat = fs.statSync(full);
                  return { name: e.name, title: docTitle(full, e.name), size: stat.size, mtime: stat.mtime.toISOString() };
                })
                .sort((a, b) => a.title.localeCompare(b.title));
              return sendJson(res, 200, { dept, docs });
            }
            if (url.pathname === "/__console/knowledge/file" && req.method === "GET") {
              const name = sanitiseName(url.searchParams.get("name") || "");
              if (!name || !DOC_EXT.has(path.extname(name).toLowerCase())) {
                return sendJson(res, 400, { detail: "Bad document name" });
              }
              const full = path.join(dir, name);
              if (!fs.existsSync(full)) return sendJson(res, 404, { detail: "Not found" });
              return sendJson(res, 200, {
                dept,
                name,
                title: docTitle(full, name),
                content: fs.readFileSync(full, "utf8"),
              });
            }
            return sendJson(res, 404, { detail: "Unknown knowledge route" });
          } catch (exc) {
            return sendJson(res, 500, { detail: exc.message });
          }
        }

        const folder = url.searchParams.get("folder") || "";
        const spec = FOLDERS[folder];
        if (!spec) return sendJson(res, 400, { detail: `Unknown folder: ${folder}` });
        const root = path.join(uploadsDir, folder);

        try {
          if (url.pathname === "/__console/files" && req.method === "GET") {
            return sendJson(res, 200, { folder, root, files: listDir(root, root, spec.recursive) });
          }

          if (url.pathname === "/__console/upload" && req.method === "POST") {
            if (!spec.writable) return sendJson(res, 403, { detail: `${folder} is read-only` });
            const rawName = url.searchParams.get("name") || req.headers["x-filename"] || "";
            const split = splitUploadName(rawName, Boolean(spec.subdirs));
            if (!split) return sendJson(res, 400, { detail: "Missing or invalid file name" });
            const [dir, file] = split;
            const body = await readBody(req, MAX_UPLOAD_BYTES);
            const targetDir = dir ? path.join(root, dir) : root;
            const target = path.join(targetDir, file);
            if (!target.startsWith(root)) return sendJson(res, 400, { detail: "Bad path" });
            fs.mkdirSync(targetDir, { recursive: true });
            fs.writeFileSync(target, body);
            const name = dir ? `${dir}/${file}` : file;
            return sendJson(res, 201, { folder, name, size: body.length });
          }

          if (url.pathname === "/__console/files" && req.method === "DELETE") {
            if (!spec.writable) return sendJson(res, 403, { detail: `${folder} is read-only` });
            const rel = (url.searchParams.get("name") || "").replace(/\\/g, "/");
            const target = path.resolve(root, rel);
            if (!rel || !target.startsWith(path.resolve(root) + path.sep)) {
              return sendJson(res, 400, { detail: "Bad path" });
            }
            if (!fs.existsSync(target)) return sendJson(res, 404, { detail: "Not found" });
            const isDir = fs.statSync(target).isDirectory();
            if (isDir && !spec.subdirs) return sendJson(res, 400, { detail: "Not a file" });
            fs.rmSync(target, { force: true, recursive: isDir });
            return sendJson(res, 200, { folder, name: rel, deleted: true, directory: isDir });
          }

          return sendJson(res, 404, { detail: "Unknown console route" });
        } catch (exc) {
          return sendJson(res, 500, { detail: exc.message });
        }
      });
    },
  };
}
