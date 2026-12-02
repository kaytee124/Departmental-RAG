# Local Document Intelligence & Retrieval

A privacy-first document retrieval and optional RAG system for this self-hosted Enterprise AI Platform.

**Principle:** Your documents are the source of truth. The LLM is optional.

The platform can operate entirely without an LLM for semantic document search, while providing an optional generative layer when users need synthesized answers, summaries, comparisons, or reasoning over retrieved documents.

This document is the **architecture and implementation README** for the knowledge layer. Code paths and APIs below match what is built in this repo.

---

## 1. What this system does

The organization ingests internal documents and makes them searchable with semantic understanding, not keyword matching alone.

Example queries:

- "Find the contract mentioning early termination."
- "Where is our enterprise refund policy?"
- "Show me documents related to customer onboarding."
- "Find the section discussing data retention."
- "What documents mention our 30-day cancellation policy?"

Pipeline:

```text
Documents
    ↓
Document Processing
    ↓
Chunking
    ↓
Local Embedding Model
    ↓
Vector Database
    ↓
Semantic Retrieval
    ↓
Relevant Documents / Passages
```

No LLM is required for this process.

**In this repo:** Knowledge folders live under `data/company_documents/{department}/Knowledge/`.
Departments are database-backed; Superadmin can add new ones (`POST /auth/admin/departments`),
which seeds `{key}.read` / `{key}.write`, starter roles, and Knowledge/Working/Temporary folders
when `rag_enabled` is true. Seeded RAG departments: `hr`, `bd`, `compliance`, `audit`. Index with:

```bash
uv run python scripts/index_rag_knowledge.py
```

### PDF ingestion: converter tool and page cache

`RAG_PDF_BACKEND` decides where a PDF's text comes from when it is indexed:

| Value | What the indexer does | Used by |
|-------|-----------------------|---------|
| `pypdf` (default) | Reads the PDF's text layer in-process. There is no OCR and no layout analysis: a scanned page yields no text, and a table arrives as loose words. | CI and the API image |
| `cache` | Reads per-page Markdown that the converter in `tools/pdf_convert` wrote beforehand. | Hosts where the converter has been run |

`.md`, `.txt` and `.docx` files are read directly in both cases.

**The converter is a separate tool.** `tools/pdf_convert` is its own uv project with its own
lockfile and environment (Marker, PyMuPDF, torch). The app never imports it and it never
imports the app, so those packages, and the licence terms they carry, stay out of the API
image. The two sides share one folder and nothing else:

```text
data/rag_cache/<sha256 of the PDF>/<engine id>/manifest.json
data/rag_cache/<sha256 of the PDF>/<engine id>/pages/000001.md    one file per page
```

`manifest.json` records every page: its status, the engine that produced the text, the
seconds spent and the number of characters.

| Status | Meaning |
|--------|---------|
| `ok` | The primary engine's text was accepted. |
| `escalated` | The primary engine returned nothing, too little or garbled text for a page that has visible content, and the VLM's transcription was used instead. |
| `empty` | There is nothing to read: a blank page, or one that carries only a running header and footer. |
| `failed` | The page has visible content that no engine could read. The reason is in the manifest. |

The manifest is rewritten after every batch of 100 pages, so a run that is killed continues at
the first unfinished page when the same command is run again. A page is never dropped
silently: the converter lists failed pages and exits with code 2, and the indexer counts them
in `failed_pages`.

**Convert, then index**

```bash
# once: create the converter's own environment
uv sync --project tools/pdf_convert

# convert every PDF under the knowledge folders; run the same command again to resume
uv run --project tools/pdf_convert pdf-convert data/company_documents \
  --cache data/rag_cache --engine marker --mode fast \
  --figures ollama:qwen2.5vl:7b --tables ollama:qwen2.5vl:7b

# index from the cache (engine id includes the figure and table steps when they ran)
RAG_PDF_BACKEND=cache \
RAG_PDF_ENGINE=marker-fast+fig-qwen2.5vl-7b+tab-qwen2.5vl-7b \
  uv run python scripts/index_rag_knowledge.py
```

| Env | Purpose |
|-----|---------|
| `RAG_PDF_BACKEND` | `pypdf` (default) or `cache` |
| `RAG_PAGE_CACHE_DIR` | Cache root, default `data/rag_cache` (git-ignored) |
| `RAG_PDF_ENGINE` | Which cache entry to read: the engine id the converter prints, e.g. `marker-fast` |

With `RAG_PDF_BACKEND=cache`, a PDF without a complete cache entry is reported as
`needs_conversion` and left unindexed. It is not read with pypdf instead: a visible gap is
better than an index that is silently weaker than it claims to be.

When the API runs in Docker with the test-console override
(`frontend/docker/compose.testconsole.yml`), mount `data/rag_cache` into the
container at `/app/data/rag_cache` (read-only) so Ask/Search see the same page
Markdown the host indexer used. The base compose file already mounts
`data/company_documents`.

| Converter option | Engine id | What it does |
|------------------|-----------|--------------|
| `--engine marker --mode fast` | `marker-fast` | CPU only. Uses the text layer where it is sound, and Marker's ONNX layout and OCR models for scanned pages and tables. |
| `--engine marker --mode balanced` | `marker-balanced` | Adds Marker's VLM for scans, tables and maths. Needs an NVIDIA GPU and Docker: Marker runs the model in a vLLM container (a 28 GB image, which reserves 85 % of the card's memory). The converter starts that server before the first page and stops if it cannot start. Starting it took 5 and 15 minutes in two attempts on the test laptop; Marker allows 10 minutes unless `SURYA_INFERENCE_STARTUP_TIMEOUT` is raised. |
| `--engine pymupdf` | `pymupdf` | Text layer and tables through PyMuPDF4LLM. It has no OCR in this setup, so scanned pages are recorded as `failed`. |
| `--figures ollama:<model>` | `<primary>+fig-<model>` | After Marker, every drawn chart or diagram is cropped and described by a local Ollama vision model. The description is written into the page as `Figure (described from the image by <model>): …`, so it is chunked and cited like any other passage. Pages whose figure call failed are listed and the converter exits with code 2. |
| `--tables ollama:<model>` | `<primary>+tab-<model>` | Marker's table-correction step, through the same Ollama service. By default (`--tables-when split`) only tables whose body rows look split are shown; a correction that drops more than three words of the original is refused; tables of contents are never shown. |
| `--vlm ollama:<model>` | `<primary>+ollama-<model>` | Escalation tier: only the pages that trip the quality gate are sent, one page image per request, to a local Ollama server. |

Marker 2.2 also removes, by position alone, any short block at the very top or bottom of a
page. On the benchmark file that deleted the closing paragraph of 7 of 180 text pages, so the
converter turns that rule off. Headers and footers that Marker's layout model recognises are
still removed. `--marker-positional-margins` restores Marker's default.

Marker looks for lines that hold a formula and reads those from the page image, on pages that
have a text layer as well. Now and then it takes a number in an ordinary sentence for a
formula and writes it digit by digit, `$3 7$` for 37. A search for the number then finds
nothing. On the 10,000-page benchmark file this happened to 23 of the 10,000 figures planted
on the pages, 22 of them on pages with a text layer. The converter writes such a span back as
the number; a formula, or anything that is not one well-formed number, stays as Marker wrote
it.

The manifest records the converter's settings as well. A cache entry written under other
settings is neither continued nor passed off as current: the converter stops and asks for
`--force`.

**What the indexer does with the pages.** It reads one page at a time, so memory does not grow
with the size of the document. Every chunk stores its page and its section (the heading path,
e.g. `4. Finance > 4.2 Tax rules`), and search results and Ask citations return both. A chunk
ends at a page break and carries its last words into the next page. A Markdown table is never
cut through a row; a table longer than one chunk is split between rows with its header
repeated. A document is re-indexed only when its content, its converted text, the chunk
settings or the embedding model changed, and its old chunks are replaced in one transaction.

#### Benchmark (23 November 2026)

`tools/pdf_convert/bench.py` generates a PDF whose content is known, runs an engine on it and
scores the cache the engine leaves behind. The test file has 300 pages: 120 of prose, 60 in
two columns, 60 with tables and 60 that are images of pages, with no text layer. A second
file has 10,000 pages of the same mix. Results and logs are written outside the repository
(`%TEMP%\eap_load\rag_bench`).

**Text quality on the 300-page file.** Word recall is the share of the words planted on a
page that are in the engine's output for that page.

| Engine | Digital pages (240) | Scanned pages (60) | Tables returned as tables | Pages without text |
|--------|---------------------|--------------------|---------------------------|--------------------|
| pypdf (the default backend) | 1.000 | 0.000 | 0.000 | 60 empty, and no error is raised |
| PyMuPDF | 1.000 | 0.000 | 1.000 | 60 recorded as `failed` |
| Marker fast | 1.000 | 1.000 | 1.000 | 0 |
| Marker balanced | 1.000 | 1.000 | 1.000 | 0 |
| Marker fast + Qwen2.5-VL 3B or 7B | as Marker fast | as Marker fast | as Marker fast | 0; no page tripped the gate, so the VLM was never called |
| Qwen2.5-VL 7B reading the scans (20 sampled pages) | not run | 1.000 | 0.998 | 0 |
| Qwen2.5-VL 3B reading the scans (same 20 pages) | not run | 0.861 | 1.000 | 2 `failed`: the model looped until the token limit |

**Speed and memory on the 300-page file.** The test machine is a laptop in daily use: Intel
i9-13900H (14 cores), 31.7 GB of RAM, an RTX 4060 Laptop GPU with 8 GB, Windows 11. Other
programs took 4 to 9 cores during the runs, and the processor spent much of the time below
its top frequency. The same engine was about three times faster in its best run than in its
slowest. The figures rank the engines; they do not size a server.

| Engine | Pages per second | Scanned and table pages per second | Converter memory | GPU memory in use |
|--------|------------------|------------------------------------|------------------|-------------------|
| pypdf | 38 | scans not read | 0.1 GB | none |
| PyMuPDF | 0.54 | tables 0.73; scans not read | 0.3 GB | none |
| Marker fast | 0.51 to 1.50 over five runs | 0.40 to 1.71 | 1.3 GB | none |
| Marker balanced | 0.50 | 0.47 | 2.2 GB, plus the vLLM container (not measured) | 7.3 GB |
| Qwen2.5-VL 3B reading the scans | not run | 0.04 | 0.4 GB | 4.7 GB |
| Qwen2.5-VL 7B reading the scans | not run | 0.03 | 6.1 GB, 5.8 GB of it Ollama | 7.1 GB |

Two of the five Marker fast runs had the Qwen tier switched on; it was never called. The 7B
model does not fit in 8 GB of video memory: Ollama kept 84 to 89 % of it on the GPU and ran
the rest on the CPU.

Those runs were hours apart. Marker fast and Marker balanced were therefore also run back to
back on the same 40 scanned and table pages: fast 0.36 pages per second, balanced 0.32, fast
again 0.36, with word recall 1.000 each time. On this machine the GPU mode was neither faster
nor more accurate than the CPU mode.

**The 10,000-page file** was converted with Marker fast on the CPU.

- All 10,000 pages are `ok`: none failed, none came back empty, none went to a VLM. Word
  recall rounds to 1.000 in each of the four page classes, and 99.99 % of table cells came
  back as cells.
- Converting took 1 h 42 min of converter time, 1.64 pages per second on average. Batches of
  100 pages ran at 0.5 to 3.6 pages per second on the same page mix. Converter memory peaked
  at 1.5 GB, against 1.3 GB for the 300-page file.
- The run stopped four times and resumed each time. The benchmark killed the converter once
  the manifest held 3,000 pages, and the laptop lost mains power three times, at which the
  benchmark stops the converter and waits. Each of the five converter processes began at the
  first page missing from the manifest (pages 1, 2,001, 3,001, 5,801 and 6,501). Only the
  batch in progress at a stop was converted again.
- Each page carries one planted figure that a test question asks for. 25 of the 10,000 were
  not in the output as written. 23 were spelled as a formula, which the converter now
  corrects (see above). One was written as a formula together with its unit, which the
  converter leaves alone. One was misread on a scanned page (`361,841.7.1` for
  `361,841.71`). The figures in this section are from the run before the correction. When
  the 83 pages that held a formula were converted again afterwards, the planted figure was
  found on 82 of them, up from 59.
- Indexing the cache gave 95,600 chunks in 47 minutes, with the embedding model on the CPU.
  Indexer memory peaked at 790 MB, against 783 MB for the 300-page file: it does not grow
  with the document.

**Retrieval.** Each file has 200 questions, each about a fact planted on one known page.
About half reuse the page's wording and half paraphrase it. The text was chunked at 500
characters with an overlap of 50 (the values in the local `.env`; the defaults are 1000 and
100) and embedded with `all-MiniLM-L6-v2`. Recall@5 is the share of questions for which a
chunk from the right page is among the five results. MRR is the mean of 1/rank of the first
such chunk, counted as 0 when there is none. These figures and the latencies below come from
`retrieval_eval.py`, which is kept with the results outside the repository: it runs the app's
retriever against a separate database, and the converter project never imports the app.

| Text from | Pages in the index | Chunks | Recall@5 | MRR | Recall@5 on scanned pages | Recall@5 on table pages |
|-----------|--------------------|--------|----------|-----|---------------------------|-------------------------|
| pypdf, 300 pages | 240 of 300 | 1,765 | 0.525 | 0.516 | 0.000 | 0.275 |
| PyMuPDF, 300 pages | 240 of 300 | 2,259 | 0.595 | 0.557 | 0.000 | 0.600 |
| Marker fast, 300 pages | 300 of 300 | 2,869 | 0.735 | 0.676 | 0.825 | 0.600 |
| Marker fast, 10,000 pages | 10,000 of 10,000 | 95,600 | 0.615 | 0.581 | 0.625 | 0.525 |

On the 300-page file better text gives better retrieval: 21 points over pypdf, from the
scanned pages and the tables. On the 10,000-page file the text is as good, and the retriever
is the limit:

- For questions that reuse the page's wording, vector search had the right page among its 8
  candidates for 2 % of them, because thousands of generated chunks read almost alike.
  Keyword search had it for 57 %.
- For paraphrased questions it is the other way round: vector search 65 %, keyword search
  0 %. The keyword query (`websearch_to_tsquery`) requires every word of the question to be
  in the chunk.

Two other forms of the keyword query were measured and not adopted. Matching any word of the
question lowered recall@5 to 0.450, most likely because Postgres ranks without regard to how
rare a word is. Requiring every word first, and falling back to any word when that finds
nothing, raised recall@5 to 0.665 and the median time of the keyword search from 3 ms to
198 ms (874 ms at the 95th percentile).

**Search latency and the vector index.** One search (embed the question, vector search,
keyword search, merge) took 101 ms at the median and 124 ms at the 95th percentile on the
300-page index, and 548 ms and 647 ms on the 10,000-page index. There, nearly all of it is
the exact vector scan over 95,600 chunks.

An HNSW index with pgvector's default parameters cut the vector search to about 50 ms, and it
changed the results:

| `hnsw.ef_search` | Questions of 200 with the same 8 chunks as the exact scan | Median time |
|------------------|-----------------------------------------------------------|-------------|
| 40, the default | 119 | 48 ms |
| 100 | 136 | 50 ms |
| 200 | 161 | 49 ms |
| 400 | 176 | 51 ms |
| exact scan, no index | 200 | 418 ms |

With the index in place, recall@5 on the 10,000-page file fell from 0.615 to 0.480. The index
was to be added only if it returned the same 8 chunks as the exact scan. It does not, so
migration 0015 creates no vector index and vector search stays exact. Pages generated from
templates are a hard case for an approximate index, so the comparison is worth repeating on
real documents before the index described in [PHASE4_ADDON.md](PHASE4_ADDON.md) section 2.3
is added. The vector query already sets `hnsw.iterative_scan = strict_order`, so that with
an index a department filter cannot leave it short of rows: no query returned fewer than 8
in this test. In the development container the index has to be built with
`max_parallel_maintenance_workers = 0`, because a parallel build needs more shared memory
than the container's 64 MB `/dev/shm`. The build took 31 s and the index was 197 MB.

A cheaper gain is in how Postgres stores the vectors. A chunk row is larger than 2 kB, so
Postgres keeps the vector outside the row and the exact scan fetches each one separately.
Keeping it in the row (`ALTER TABLE rag_chunks ALTER COLUMN embedding SET STORAGE PLAIN`,
then rewriting the existing rows) cut the exact scan from 416 ms to 135 ms on the same 60
questions, with the same 8 chunks for each. The whole search on the 10,000-page index went
from 548 ms to 218 ms, with recall unchanged. This was measured in the benchmark database
only and is not in a migration.

**Which engine to use.** The rule was set before the runs. On the CPU: the engine with the
highest word recall on the 300-page file. With a GPU: the engine with the highest word recall
on scanned and table pages that sustains one page per second on them. An engine other than
Marker becomes the default only if it beats Marker by 5 points, and a tie goes to the engine
with fewer licence restrictions.

- **CPU: Marker fast.** It is the only CPU engine that read the scanned pages. Its word
  recall over all 300 pages is 1.000, against 0.800 for pypdf and for PyMuPDF.
- **With a GPU: Marker fast as well.** On scanned and table pages every engine that reads
  scans scored 1.000, except Qwen2.5-VL 3B at 0.861. Nothing beats Marker by 5 points, and
  between the two Marker modes the tie goes to fast, which carries fewer licence terms (see
  below). No engine met the speed condition reliably on this laptop. On those pages Marker
  fast ran at 1.5 and 1.7 pages per second in two of its five runs and at 0.4 to 0.5 in the
  other three, Marker balanced at 0.47 and 0.32, and the Qwen models at 0.03 to 0.04 when
  they read every scan themselves.
- **VLM tier: optional.** `--vlm ollama:qwen2.5vl:7b` can be added as a safety net for pages
  Marker cannot read. No page of this corpus tripped the gate, so the benchmark does not show
  how much the tier helps. The 3B model is weaker and its licence is for research only.
- **Figures and split tables:** on the later 194-page policy set (below), every figure goes
  to Qwen2.5-VL 7B during conversion, and Marker's table check runs on tables whose rows look
  split. Scans stay on Marker fast. See that section for the numbers and the rules that fixed
  those choices before the arms ran.

`RAG_PDF_ENGINE` therefore defaults to `marker-fast`. With figures and the table check the
engine id becomes `marker-fast+fig-qwen2.5vl-7b+tab-qwen2.5vl-7b`.

**Licences.** The converter's dependencies carry terms that the app's own dependencies do
not, which is why the converter is a separate project. No production licence has been chosen.

| Component | Needed for | Licence |
|-----------|------------|---------|
| marker-pdf, surya-ocr, indra-ocr, pdftext (code) | Marker, both modes | Apache-2.0 |
| Indra model weights | Marker, both modes | Modified OpenRAIL-M: free for research, personal use and startups under $20M in funding or revenue; not for a service that competes with Datalab's API |
| Surya model weights | Marker balanced | Modified AI Pubs Open RAIL-M: free for research, personal use and startups under $5M in funding or revenue |
| vLLM | Marker balanced | Apache-2.0 |
| PyMuPDF | `--engine pymupdf`, the benchmark's page generator and the tool's tests. It is installed with the tool whichever engine is used | AGPL-3.0, or a commercial licence from Artifex. The `pymupdf4llm` and `pymupdf_layout` wheels state no licence in their metadata |
| Qwen2.5-VL 7B | `--figures`, `--tables`, `--vlm ollama:qwen2.5vl:7b` | Apache-2.0 |
| Qwen2.5-VL 3B | `--vlm ollama:qwen2.5vl:3b` | Qwen Research License: non-commercial use only. Ollama shows Apache-2.0 for this tag; the model's own repository does not |
| Granite Vision 4.1 4B | figure-model comparison on the policy set | Apache-2.0 |
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | `RAG_RERANKER_MODE=cross_encoder` | Apache-2.0 |
| Ollama | figures, table check, and the VLM tier | MIT |
| pypdfium2 | the converter itself: page count, blank-page check, page images for the VLM | BSD-3-Clause or Apache-2.0, plus the licences of the PDFium binary it bundles |
| pypdf | the default backend, inside the app | BSD-3-Clause |

**What the benchmark does not show.**

- The pages are generated: clean fonts and simple tables. The scans are images of such pages
  at 150 dpi with a skew of up to 2°, blur, noise, uneven light and JPEG compression. Real
  scans with stamps, handwriting, faint print or stronger distortion will score lower, and
  those are the pages the VLM tier is for.
- One real document was converted, the 35-page PRD under `Nextphase/`: 34 pages `ok`, none
  failed, and one `empty` that carries only the running header and footer. There is no ground
  truth for it. Outside the running header and footer, which Marker removes, 98 % of the
  words in its text layer are in Marker's output.
- Throughput was measured on a laptop under other load, mostly with one run per
  configuration.
- The Qwen models read 20 sampled scanned pages, not all 60.
- Retrieval on that file was measured with one embedding model and templated questions. A
  later run on a 194-page policy set (below) tested a reranker, other 384-dimension embedding
  models, and figure descriptions.

#### Policy set (24 November 2026): figures, VLM routing and search

A second benchmark, kept outside the repository under `%TEMP%\eap_load\rag_bench\policy_set`,
uses three files that together have 194 pages:

- a generated 50-page operations manual with planted charts, diagrams, hard tables and hard
  scans;
- NIST SP 800-61r2, *Computer Security Incident Handling Guide* (80 pages, including a
  withdrawal-notice page), with 20 pages replaced by degraded scans of themselves;
- NIST SP 800-88r1, *Guidelines for Media Sanitization* (64 pages), likewise with 20 scanned
  pages.

The plan named a GAO telework report as the second public file. That site returned HTTP 403
to both curl and PowerShell's web client, so the plan's reserve (SP 800-61r2) was used
instead. The real figures on these two files are seven diagrams and no data chart; chart
results therefore rest on the 18 generated charts.

About 240 questions (60 per public file, 120 from the planted facts) were written from the
PDFs and page images, not from any engine's output. Each has a file, page, answer text and
kind (`exact`, `paraphrase`, `table_cell`, `scan`, `chart`, `diagram`). They were split in
half by a fixed seed (`20261124`) within each (file, kind) pair before the first search run:
settings were chosen on the tuning half and reported on the held-out half. Rules for which
vision model wins, and when the vision model becomes the standing route for tables or scans,
were written down before the conversion arms ran (`rules.md` next to the corpus).

**Figures.** Marker's own figure step cannot be used with mode `fast`: on this set its layout
step labelled none of the 33 figures as a Picture, Figure or Diagram. The converter finds
drawn regions itself (`pdf_convert.figure_regions`), asks the model about each, drops
Marker's reading of a described figure when the description restates it, and keeps captions,
footnotes and unrestated text. Qwen2.5-VL 7B stated 234 of 258 figure facts (0.907);
Granite Vision 4.1 4B stated 188 (0.729); Marker fast alone had 81 (0.314). Neither model
invented a number that its figure does not print. Qwen is the figure model. Descriptions are
labelled `Figure (described from the image by <model>):` and each gets its own chunk.

**Tables and scans.** The standing route for a page kind changes only when a vision arm beats
Marker fast by 5 points or more on that kind. On the strict table score (the cell in the one
output row that holds its row label), no arm beats Marker fast on the generated hard tables;
on the public table pages the vision arms do, but on the lenient (attachable) score Marker
already has every chosen cell, so what they buy is rows written row for row, not missing
text. The form that never made anything worse is kept: Marker fast plus `--tables
ollama:<model>` with default `--tables-when split`, refuse a correction that loses more than
three words, never show tables of contents. On the three whole files that check showed 29
tables to the model, took 22 corrections and refused 6. Scans stay on Marker fast (word
recall 0.997; no arm +5 points). The quality gate keeps its three checks; no new gate flag
was added.

The conversion used for search is therefore
`marker-fast+fig-qwen2.5vl-7b+tab-qwen2.5vl-7b`.

**Search.** The harnesses stay outside the repository. On this set they score the right page
among the five results and whether the answer text is in those passages, and they can run
end-to-end through `RAGService.search` (scope guard and relevance filter included). Settings
were kept only when they added at least 2 points on the tuning half, cost no question kind
more than 2, and kept the median search under 1 s on this laptop's CPU. What was adopted:

| Setting | Value |
|---------|-------|
| `RAG_DENSE_TOP_K` / `RAG_SPARSE_TOP_K` | 10 / 10 |
| `RAG_SPARSE_FALLBACK` | true (every word first; any-word matches fill the list) |
| `RAG_RERANKER_MODE` / `RAG_RERANKER_MODEL` | `cross_encoder` / `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| `RAG_RERANK_CANDIDATES` | 20 |
| `RAG_CHUNK_SIZE` / `RAG_CHUNK_OVERLAP` | 500 / 50 |
| `RAG_COMPACT_TABLES` | true |
| `RAG_ST_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` (kept) |
| `RAG_MIN_RELEVANCE_SCORE` | 0.25 (kept; on the tuning half the best passage from the right page had a minimum similarity of about 0.26) |

Left off: prepending the file title and heading path to the embedded text; other 384-dimension
embedding models (`bge-small-en-v1.5`, `snowflake-arctic-embed-s`,
`granite-embedding-small-english-r2`); the GTE ModernBERT reranker; chunk size 1000/100 as the
default for this path. A 768-dimension Granite embedding (`ibm-granite/granite-embedding-english-r2`)
was measured in memory only on the same chunks: tuning page 0.942 / answer 0.783 against
MiniLM's 0.933 on the same 8+8 lexical setup (+0.9 points, under the +2 keep rule). It is
not a candidate without a schema change to `vector(768)`.

On the held-out half, retriever only (no scope guard, no relevance filter):

| Index and search | Page in top 5 | Answer in passages | Median search |
|------------------|---------------|--------------------|---------------|
| Marker fast, no figures, 8+8, lexical | 0.725 (e2e) | 0.467 (e2e) | ~0.3 s (e2e) |
| Figures + tables + compact tables, 10+10, fallback, MiniLM cross-encoder on 20 candidates | **0.958** | **0.875** | 0.80 s |

End-to-end through `RAGService.search` on the same winning index and settings: held-out page
0.842 / answer 0.758 (13 of 120 questions refused by the scope guard as
`cross_department`; the relevance filter removed one right page). Tuning half e2e: page 0.908
/ answer 0.825 (9 refusals; filter removed 0 right pages). The scope guard was not changed.
Per-kind held-out e2e page hit (about 20 questions each, indicative only): exact 0.95,
paraphrase 0.60, table cell 0.90, scan 0.90, chart 0.75, diagram 0.95.

**Confirmation on the 10,000-page index** (same 95,600 chunks, no HNSW, no re-embedding):

| Search | Recall@5 | Median search |
|--------|----------|---------------|
| Today's defaults before this work (8+8, lexical, no fallback) | 0.615 | 0.21 s |
| Chosen settings (10+10, fallback, cross-encoder on 20) | 0.645 | 0.80 s |
| 50+50, fallback, lexical | **0.730** | 0.49 s |
| 50+50, fallback, cross-encoder on 50 | 0.715 | 1.47 s |

At that scale the wider lists help more than the cross-encoder. The defaults in `.env.example`
stay on the policy-set winners; the comment there notes the 50+50 lexical combination for
large collections.

**ColPali-style visual search** was measured only, in a scratch environment that does not
touch the app's lockfile. `vidore/colqwen2-v1.0-hf` (Apache-2.0) on the same 194 pages and
240 questions: right page in the top five for 0.979 of them (chart 40/40, diagram 40/40);
median question time 269 ms on the GPU and 617 ms on the CPU (24 questions for the CPU
timing); index about 188 KB per page in float16 (35.7 MB file); peak GPU memory 4.5 GB. That
is more than 10 points above figure descriptions with text search on chart and diagram
questions, which is the plan's bar for proposing a separate integration. Nothing was
integrated.

**Ask.** When a retrieved passage starts with the figure-description label, the Ask prompt
gains one line: the passage is a machine reading of an image, and the answer says so when it
relies on a number from it. Generated Ask answers were not scored on the policy set (the app
ran on the mock Claude at that time).

#### Ask answer models (Ollama default, Claude on request)

Retrieval still uses MiniLM (embeddings only — it never writes the reply). After passages
are found, Ask writes the reply with a **selectable LLM**. If retrieval finds nothing,
Ask returns a fixed `retrieval-only` refusal and does **not** call Ollama or Claude.

**Catalog Ask.** Inventory questions (“What are the key policies I should know?”, list/show
policies, what’s in the Knowledge library) skip hybrid retrieve and list indexed
`rag_documents` titles for the department (filesystem fallback if the DB is empty), with
`stop_reason=catalog`. An optional 2–3 sentence LLM blurb may introduce the titles only;
it must not invent policy rules. After a DB wipe, re-index before Ask or catalog will
report that nothing is indexed.

| Setting | Purpose |
|---------|---------|
| `ASK_LLM_DEFAULT` | `ollama` (default) or `claude` when the request omits `llm` |
| `OLLAMA_BASE_URL` | Local Ollama HTTP API, default `http://127.0.0.1:11434` (the API container uses `http://host.docker.internal:11434`) |
| `OLLAMA_ASK_MODEL` | Chat model for Ask, default `qwen2.5:7b` (Apache-2.0; pull before use) |
| `OLLAMA_ASK_TIMEOUT_SECONDS` | Request timeout for `/api/chat` |

```bash
ollama pull qwen2.5:7b
# optional: keep the model resident so Ask generation stays warm
ollama run qwen2.5:7b
```

**First-hit latency.** API lifespan warms MiniLM and (when configured) the CrossEncoder in a
background thread so cold HF load happens at boot, not on the first analyst click. Loaders
prefer `local_files_only` from the HF cache, then fall back online. Relevance filtering
reuses the query embedding from hybrid retrieve (one MiniLM pass per Ask). After warmup,
empty-hit Ask should be near steady-state; with hits on CPU, Ollama 7B generation is the
remaining floor. Compose runs Ollama (`OLLAMA_BASE_URL=http://ollama:11434` in the API
container); `up.ps1` / `ollama-init` pull `OLLAMA_ASK_MODEL`.

**Knowledge sync.** With `RAG_SCAN_ENABLED=true`, boot reconciles each department Knowledge
folder with `rag_documents` (index new/changed via hash+fingerprint skip; purge deleted
rows/chunks), and a watchdog listener keeps the index updated for add/update/remove while
the API runs. Manual `uv run python scripts/index_rag_knowledge.py` remains for `--force`.

The Assistant and Knowledge Ask UIs send `llm: "ollama" | "claude"` per question. The same
retrieved passages are passed to either writer. Answers should cite filename, page and
section so a reader can open the source. If Ollama is down or the model is missing, Ask
returns HTTP 503 with a short message. Claude still follows `CLAUDE_CLIENT_MODE`
(`mock` or `live`).

**Licences added for this work** (read from each model's own repository before download):

| Component | Needed for | Licence |
|-----------|------------|---------|
| Qwen2.5-VL 7B | `--figures` / `--tables` / `--vlm` | Apache-2.0 |
| Granite Vision 4.1 4B | figure-model comparison only | Apache-2.0 |
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | `RAG_RERANKER_MODE=cross_encoder` | Apache-2.0 |
| `vidore/colqwen2-v1.0-hf` | visual-search probe only | Apache-2.0 |

**What this run does not show.** There is no real data chart in the public files. Real figures
are seven diagrams. Figure results rest on about 25 generated and 12 real figures. Timings
are from this laptop and rank options; they do not size a server. The laptop entered a
low-power state once during a long Ollama request; that request is disclosed in the working
notes and was excluded from the per-table time. Downloads for the compared models sat outside
the repository. Nothing from this work has been committed.

---

## 2. RAG vs retrieval

**RAG** = Retrieval-Augmented Generation: retrieve context, then generate an answer with an LLM.

Retrieval is valuable **by itself**. This platform separates two layers:

```text
                 KNOWLEDGE LAYER
                       │
Documents → Embeddings → Vector Store → Retriever
                                         │
                         ┌───────────────┴───────────────┐
                         ↓                               ↓
                  Search Mode                       Ask Mode
                  No LLM required                  LLM optional
```

The retrieval system remains useful even when no generative model is installed.

---

## 3. Search Mode

Search Mode does **not** require an LLM.

The user submits a query; the system embeds it, searches the vector store, ranks chunks, and returns passages with sources.

**Advantages:** low latency, no generation cost, fully local embeddings, auditable provenance, works on modest hardware.

Search Mode is a **first-class product feature**, not a fallback when no LLM is available.

### Implementation (this repo)

| UI button | Endpoint | LLM? |
|-----------|----------|------|
| **Search** | `POST /knowledge/{department}/search` | No |

```bash
curl -s -X POST http://localhost:8001/knowledge/hr/search \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"query":"annual leave days","top_k":5}'
```

Response shape: `{ "query", "results": [ { document_id, chunk_id, filename, content, score, department_id, page?, section? } ] }`.

**Out of scope:** HTTP **400** (e.g. HR asking “what time is it in Ohio” or “what is BD working on”).

---

## 4. Ask Mode

Ask Mode adds an optional LLM on top of the same retriever.

```text
User Question
      ↓
Query Embedding
      ↓
Retriever
      ↓
Relevant Document Chunks
      ↓
Context Assembly
      ↓
Optional LLM
      ↓
Answer + Citations
```

The LLM interprets retrieved company context. It is **not** the company’s database.

### Implementation (this repo)

| UI button | Endpoint | LLM? |
|-----------|----------|------|
| **Ask** | `POST /knowledge/{department}/ask` | Optional (Claude mock/live) |

Also available: `POST /agents/{department}/query` (same grounding; prefer `/knowledge/.../ask` for new UI).

**Out of scope:** HTTP **200** with a refuse message; Claude is **not** called.

**No matching docs:** refuses rather than inventing policy.

---

## 5. Documents are the source of truth

```text
Company Documents
       ↓
   Source of Truth
       ↓
   Retrieval Layer
       ↓
Optional LLM
```

If company documents say one thing and the model’s general knowledge says another, **retrieved documents win**. Answers must be grounded and cite sources when possible.

---

## 6. Local-first architecture

Designed to run inside the organization’s infrastructure (local server or company cloud). Embeddings and the vector store do not require a cloud embedding API.

```text
                    COMPANY AWS / LOCAL SERVER
┌────────────────────────────────────────────────────┐
│  Documents → Process → Chunk → Local Embeddings    │
│       → Vector DB → Retriever                      │
│            ├─→ Search Results                      │
│            └─→ Optional LLM → Answer               │
└────────────────────────────────────────────────────┘
```

**This repo defaults:**

- Embeddings: local Sentence Transformers (`RAG_EMBEDDER_MODE=sentence_transformers`)
- Vector store: Postgres **pgvector + FTS** (`RAG_VECTOR_BACKEND=postgres`, shared `DATABASE_URL`)
  or in-memory for unit tests (`RAG_VECTOR_BACKEND=memory`). See [PHASE4_ADDON.md](PHASE4_ADDON.md).
- Ask LLM today: Claude client (`CLAUDE_CLIENT_MODE=mock|live`) — optional; Search never uses it
- OpenAI **embeddings are not used**

---

## 7. Recommended architecture (components)

```text
Documents → Document Processor → Chunker → Embedding Provider
    → Vector Store → Retriever → Search Mode | Ask Mode
```

Each piece has a clear interface so implementations can change without rewriting the app.

| Component | This repo |
|-----------|-----------|
| Processor / parse | [`app/rag/ingestion/parser.py`](app/rag/ingestion/parser.py) |
| Chunker | [`app/rag/ingestion/chunker.py`](app/rag/ingestion/chunker.py) |
| Embedding provider | [`app/rag/ingestion/embedder.py`](app/rag/ingestion/embedder.py) |
| Indexer | [`app/rag/ingestion/indexer.py`](app/rag/ingestion/indexer.py) |
| Vector store | [`app/rag/store.py`](app/rag/store.py) |
| Retriever (hybrid) | [`app/rag/retrieval/hybrid.py`](app/rag/retrieval/hybrid.py) |
| Authz / metadata filters | [`app/rag/authz/filters.py`](app/rag/authz/filters.py) |
| Query scope guards | [`app/rag/scope.py`](app/rag/scope.py) |
| `search` / `answer` | [`app/rag/service.py`](app/rag/service.py) |
| HTTP | [`app/api/v1/knowledge.py`](app/api/v1/knowledge.py) |

---

## 8–10. Embedding provider (local Sentence Transformers)

The embedding provider turns text into vectors used for similarity search.

```text
EmbeddingProvider
│
├── LocalSentenceTransformerProvider   ← default
└── HashEmbedder                       ← CI / offline only
```

Config:

```bash
RAG_EMBEDDER_MODE=sentence_transformers
RAG_ST_MODEL=sentence-transformers/all-MiniLM-L6-v2
# CI only:
# RAG_EMBEDDER_MODE=hash
```

**Why local embeddings:** offline operation, privacy, no per-token embedding API charges, predictable latency, private-network deployability.

**Re-index required** after changing mode or model — vectors are incompatible across providers.

---

## 11–13. Vector store, retrieval, metadata & permissions

Chunks store text + embedding + metadata (`document_id`, `chunk_id`, `filename`, `department_id`, `access_level`, optional `page` / `section`).

Retrieval:

```text
Query → Embedding → Vector search → Top-K → Filter / rerank → Final context
```

Vector search is an exact scan: `rag_chunks` has no vector index. The measurement behind that
is under "Search latency and the vector index" in section 1.

This platform is **single-organization, multi-department** (not multi-tenant SaaS). Isolation uses `department_id` + RBAC (`{department}.read`) + access levels (`public` | `department` | `role` | `restricted`). Filtering happens **before** results reach the client or LLM.

Query scope guards also block off-topic and cross-department questions before retrieval.

---

## 14–15. Search & Ask APIs (as implemented)

Conceptual `/api/search` and `/api/ask` map here to **department-scoped** routes (JWT department must match):

**Search**

`POST /knowledge/{department}/search`

```json
{ "query": "What is our leave policy?", "top_k": 5 }
```

**Ask**

`POST /knowledge/{department}/ask`

```json
{ "query": "Summarise our leave policy for new hires.", "top_k": 5 }
```

Swagger: http://localhost:8001/docs — tag **knowledge**.

---

## 16–19. Optional LLM & when to use Search vs Ask

```text
LLMProvider (conceptual)
│
├── ClaudeClient (mock / live)   ← Ask Mode today
└── Future LocalLLMProvider      ← optional later
```

**Use Search** when the user wants the original source (“Where does the handbook mention leave?”).

**Use Ask** when the user wants synthesis (“Summarise leave carry-over rules.”).

Without an LLM the platform still provides semantic search, passage retrieval, citations, and filtering.

---

## 20. Hallucination control

Ask Mode prompts instruct the model to:

- Answer only from retrieved context
- Not invent company policy
- Say when documents are insufficient
- Cite sources; never fabricate citations

Fallback:

> I couldn't find enough information in the available company documents to answer this confidently.

---

## 21–23. Ingestion, chunking, retrieval quality

Ingestion:

```text
Files in Knowledge/ → Read page by page → Chunk → Embed → Vector store → Index complete
```

Pages come from [`page_source.py`](app/rag/ingestion/page_source.py): the file itself, or the
page cache for PDFs when `RAG_PDF_BACKEND=cache` (see section 1). Chunking follows the
document's structure — headings, tables, page breaks — and gives every chunk a page and a
section ([`chunker.py`](app/rag/ingestion/chunker.py)).

Initial retrieval is hybrid dense + sparse + RRF + lightweight rerank. Further improvements (parent-document retrieval, stronger cross-encoders) can land without changing Search/Ask contracts.

---

## 24. Development phases (mapped to this repo)

| Architecture phase | Status here |
|--------------------|-------------|
| Document search (local embeddings, vector store) | Done |
| Provenance (ids, filenames, access control, page and section) | Done (chunks store `page` and `section`; search results and citations return both) |
| PDFs with scans and tables (converter tool + page cache) | Done, opt-in with `RAG_PDF_BACKEND=cache` |
| Hybrid / filters / rerank / scope guards | Done (baseline) |
| Ask Mode (optional LLM) | Done via Claude mock/live |
| Advanced RAG (memory, agents, tools) | Later |

---

## 25–26. Core design & provider abstraction

```text
USER → API → SEARCH | ASK → Retriever → Vector Store ← Embeddings ← Documents
```

Do not hard-code a single embedding or LLM vendor into core retrieval. Swap `EmbeddingProvider` / Claude client via config.

---

## 27. Privacy model

```text
Company Data → Company Infrastructure → Local Embeddings → Private Vector Store
    → Private Retrieval → Optional LLM
```

Search Mode keeps generation off the path. If Ask uses `CLAUDE_CLIENT_MODE=live`, that is an explicit external (or configured) LLM choice; mock mode stays local for development.

---

## 28–29. Performance & retrieval before generation

Prefer a simple stack: Python + Sentence Transformers + vector DB + FastAPI + optional LLM.

If answers are wrong, improve **chunking, embeddings, retrieval, and metadata** before scaling the LLM.

---

## 30–31. Summary

This is **not** “an LLM with documents.”

It is a **private document intelligence and retrieval system** with an optional generative layer:

```text
Documents → Chunking → Local Embeddings → Vector Store → Retrieval
                                                              ↓
                                                    Search (sources)
                                                              ↓
                                                    Ask (optional LLM + citations)
```

Benefits: local-first, privacy-focused, no mandatory embedding API, no mandatory LLM, replaceable providers, strong provenance, clear separation of knowledge and generation.

---

## Quick ops checklist

1. Place files in `data/company_documents/{hr|bd|compliance|audit}/Knowledge/`
2. `uv sync` (first ST run may download model weights)
3. `uv run python scripts/index_rag_knowledge.py`
   (for PDFs with scans or tables, convert them first and index with `RAG_PDF_BACKEND=cache`:
   see "PDF ingestion" in section 1)
4. Login → Swagger **knowledge** → Search / Ask with a matching department user
5. See also [README.md](README.md) and [PHASE4_CHANGES.md](PHASE4_CHANGES.md)
