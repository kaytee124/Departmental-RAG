import { fileURLToPath } from "node:url";
import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import consoleStorage from "./vite-plugins/consoleStorage.js";

const here = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  plugins: [
    react(),
    consoleStorage({
      uploadsDir: path.join(here, "uploads"),
      // Department Knowledge folders the RAG index is built from (read-only, for the Library page).
      knowledgeRoot: path.join(here, "..", "data", "company_documents"),
    }),
  ],
  server: {
    port: 3000,
    strictPort: true,
  },
});
