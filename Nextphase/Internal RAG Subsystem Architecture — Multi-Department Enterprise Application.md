# Internal RAG Subsystem Architecture

## 1. Document Purpose

This document defines the architecture, responsibilities, data flow, document lifecycle, retrieval strategy, synchronization mechanism, and implementation structure for the Retrieval-Augmented Generation (RAG) subsystem of the application.

The RAG subsystem is designed for a **single organization/company with multiple departments**.

It is important to distinguish this architecture from a multi-tenant SaaS architecture.

The system is **not multi-tenant**.

There is one organization, one application, and one shared RAG infrastructure. However, documents and knowledge are organized by department, and access to documents must respect the user's departmental permissions and document-level authorization.

The RAG subsystem will not initially be deployed as a separate server or microservice.

Instead, it will exist as a **standalone logical subsystem within the main application**.

This provides:

- Lower infrastructure complexity
- Lower deployment cost
- Lower network overhead
- Easier development
- Easier debugging
- Shared authentication and authorization
- The ability to extract RAG into a separate service later if required

The architecture should therefore be designed so that the internal RAG implementation can eventually be replaced by an external RAG service without requiring major changes to the rest of the application.

---

# 2. Architectural Principle

The central architectural principle is:

> **RAG should be a standalone subsystem, but not necessarily a standalone application or server.**

The main application remains responsible for:

- Authentication
- User management
- Department management
- Authorization
- Roles
- Business logic
- Application workflows
- Document ownership
- Document metadata
- User permissions

The RAG subsystem is responsible for:

- Document discovery
- Document ingestion
- Document parsing
- Document normalization
- Document versioning
- Chunking
- Metadata extraction
- Embedding generation
- Vector indexing
- Sparse indexing
- Retrieval
- Hybrid search
- Result fusion
- Reranking
- Context construction
- LLM interaction
- Citations/source references
- Index synchronization

Conceptually:

```text
                         MAIN APPLICATION
                                │
             ┌──────────────────┼──────────────────┐
             │                  │                  │
             ▼                  ▼                  ▼
       Authentication      Departments        Business Logic
       Authorization       Users              Other Modules
       Roles              Permissions
             │                  │
             └──────────────────┼──────────────────┘
                                │
                           RAG Interface
                                │
                                ▼
                     ┌──────────────────────┐
                     │      RAG SUBSYSTEM   │
                     │                      │
                     │ Query Processing     │
                     │ Retrieval           │
                     │ Hybrid Search       │
                     │ Fusion              │
                     │ Reranking           │
                     │ Context Assembly    │
                     │ Generation          │
                     │                      │
                     │ Document Ingestion   │
                     │ Document Sync       │
                     │ Chunking            │
                     │ Embeddings          │
                     └──────────┬───────────┘
                                │
                                ▼
                          ┌─────────────┐
                          │   QDRANT    │
                          │             │
                          │ Dense Index │
                          │ Sparse Index│
                          │ Metadata    │
                          └─────────────┘
```

---

# 3. Why RAG Is a Separate Subsystem

Although RAG runs inside the same application, it should not be mixed throughout the application's business logic.

For example, application code should not contain:

```python
embedding_model.embed(...)
qdrant.search(...)
reranker.rank(...)
llm.generate(...)
```

inside random controllers, services, or department modules.

Instead, the application should interact with a clean RAG interface:

```python
response = rag.answer(
    user_id=user.id,
    department_id=user.department_id,
    query=user_query
)
```

The RAG subsystem handles the rest.

This creates a clear boundary.

The application knows:

```text
"I need an answer from organizational knowledge."
```

The RAG subsystem knows:

```text
"How do I retrieve the relevant information and generate the answer?"
```

This separation also makes future migration easier.

Today:

```text
rag.answer()
        │
        ▼
Internal RAG implementation
```

Future:

```text
rag_client.answer()
        │
        ▼
RAG API
        │
        ▼
Separate RAG service
```

The rest of the application should not need to change.

---

# 4. Organizational Model

The system consists of:

```text
Company
│
├── Department A
│   ├── Documents
│   ├── Users
│   └── Knowledge
│
├── Department B
│   ├── Documents
│   ├── Users
│   └── Knowledge
│
├── Department C
│   ├── Documents
│   ├── Users
│   └── Knowledge
│
└── Department D
    ├── Documents
    ├── Users
    └── Knowledge
```

There is no tenant hierarchy.

Instead, the primary organizational boundary is:

```text
department_id
```

However, department membership alone should not automatically determine document access.

The system should support document-level permissions.

For example:

```text
Finance Department

Documents:
    Annual Financial Report
    Payroll Procedures
    CFO Strategy Document
    Expense Policy
```

A Finance employee may have access to:

```text
Annual Financial Report
Expense Policy
```

while a Finance Manager may additionally have access to:

```text
Payroll Procedures
```

and the CFO may have access to:

```text
CFO Strategy Document
```

Therefore, the RAG subsystem must respect both:

```text
Department access
+
Document-level authorization
```

---

# 5. High-Level System Architecture

The complete architecture consists of the following major components.

```text
                         APPLICATION
                              │
          ┌───────────────────┼───────────────────┐
          │                   │                   │
          ▼                   ▼                   ▼
      Auth/User          Department          Business Logic
      Management         Management
          │                   │
          └───────────────────┼───────────────────┐
                              │                   │
                              ▼                   ▼
                        RAG QUERY              DOCUMENT
                           API                 MANAGEMENT
                              │                   │
                              ▼                   ▼
                     ┌─────────────────────────────────┐
                     │          RAG SUBSYSTEM           │
                     │                                 │
                     │  Query Processing               │
                     │  Authorization Filtering        │
                     │  Hybrid Retrieval              │
                     │  Fusion                         │
                     │  Reranking                      │
                     │  Context Assembly               │
                     │  LLM Generation                 │
                     │                                 │
                     │  Document Discovery              │
                     │  Change Detection                │
                     │  Parsing                         │
                     │  Chunking                        │
                     │  Embeddings                      │
                     │  Indexing                        │
                     └───────────────┬─────────────────┘
                                     │
                           ┌─────────┴─────────┐
                           │                   │
                           ▼                   ▼
                       File Storage          Qdrant
                                               │
                                  ┌────────────┼────────────┐
                                  ▼            ▼            ▼
                               Dense        Sparse      Metadata
                               Vectors      Vectors
```

---

# 6. RAG Subsystem Internal Structure

The RAG subsystem should be organized into independent modules.

Recommended structure:

```text
rag/
│
├── __init__.py
│
├── config/
│   ├── settings.py
│   └── models.py
│
├── ingestion/
│   ├── scanner.py
│   ├── watcher.py
│   ├── parser.py
│   ├── normalizer.py
│   ├── metadata.py
│   ├── chunker.py
│   ├── embedder.py
│   └── indexer.py
│
├── synchronization/
│   ├── change_detector.py
│   ├── document_state.py
│   └── sync_manager.py
│
├── retrieval/
│   ├── query_processor.py
│   ├── filters.py
│   ├── dense.py
│   ├── sparse.py
│   ├── fusion.py
│   └── retriever.py
│
├── reranking/
│   └── reranker.py
│
├── generation/
│   ├── prompts.py
│   ├── context.py
│   └── generator.py
│
├── security/
│   ├── authorization.py
│   └── document_access.py
│
├── citations/
│   └── source_builder.py
│
├── services/
│   └── rag_service.py
│
└── repositories/
    ├── document_repository.py
    └── index_repository.py
```

The exact implementation language and framework can vary, but this logical separation should remain.

---

# 7. Two Major RAG Workflows

The RAG subsystem actually contains two different workflows.

## Workflow A — Document Ingestion

This happens when documents are:

- Added
- Modified
- Replaced
- Deleted
- Renamed
- Moved

The workflow is:

```text
Document Folder
      │
      ▼
Document Scanner
      │
      ▼
Change Detection
      │
      ├── New
      ├── Modified
      ├── Deleted
      └── Unchanged
      │
      ▼
Document Parser
      │
      ▼
Text Normalization
      │
      ▼
Document Structure Detection
      │
      ▼
Adaptive Chunking
      │
      ▼
Metadata Generation
      │
      ▼
Embedding Generation
      │
      ▼
Qdrant Index
```

## Workflow B — User Query

```text
User
 │
 ▼
Application
 │
 ▼
RAG Interface
 │
 ▼
Authorization Context
 │
 ▼
Query Processing
 │
 ├───────────────┐
 ▼               ▼
Dense Search    Sparse Search
 │               │
 └───────┬───────┘
         ▼
       Fusion
         │
         ▼
 Candidate Chunks
         │
         ▼
      Reranker
         │
         ▼
 Top Relevant Chunks
         │
         ▼
 Context Assembly
         │
         ▼
       LLM
         │
         ▼
Answer + Sources
```

---

# 8. Document Folder Monitoring

The system should not depend exclusively on users manually triggering indexing.

Instead, the RAG subsystem should periodically inspect the configured document directories.

For example:

```text
/company_documents/
│
├── Finance/
│   ├── annual_report.pdf
│   └── expense_policy.docx
│
├── HR/
│   ├── employee_handbook.pdf
│   └── leave_policy.pdf
│
├── Engineering/
│   ├── architecture.pdf
│   └── api_documentation.pdf
│
└── Operations/
    └── operations_manual.pdf
```

The scanner runs at a configurable interval.

Example:

```text
Every 5 minutes
```

or:

```text
Every 15 minutes
```

depending on system requirements.

The interval should be configurable.

---

# 9. Why Periodic Scanning Is Preferred Initially

A filesystem watcher could detect changes immediately.

However, periodic scanning has several advantages:

- Simpler implementation
- Easier deployment
- Works across different storage systems
- Works with mounted network drives
- Works with object-storage synchronization
- More predictable behavior
- Easier recovery after application restart

The architecture should therefore support both:

```text
Periodic Scanner
```

and eventually:

```text
Real-Time File Watcher
```

without changing the rest of the ingestion pipeline.

---

# 10. Document Change Detection

The system must determine whether a document is:

1. New
2. Unchanged
3. Modified
4. Deleted

Simply checking filenames is insufficient.

A document could remain:

```text
policy.pdf
```

while its contents change.

Therefore, the system should maintain document state.

Recommended metadata:

```text
document_id
department_id
file_path
file_name
file_size
modified_timestamp
content_hash
document_version
indexed_at
index_status
```

The most reliable change detection mechanism should be based on a content hash.

Example:

```text
SHA-256(document contents)
```

Suppose the existing document has:

```text
hash = ABC123
```

The scanner discovers:

```text
hash = XYZ789
```

The system knows the document has changed even if:

- Filename is unchanged
- Path is unchanged
- File extension is unchanged

---

# 11. Document Lifecycle

Each document should have a lifecycle.

```text
DISCOVERED
    │
    ▼
PENDING
    │
    ▼
PROCESSING
    │
    ▼
INDEXED
```

If an error occurs:

```text
PROCESSING
    │
    ▼
FAILED
```

The system should allow retry.

For modifications:

```text
INDEXED
   │
   ▼
CHANGED
   │
   ▼
PROCESSING
   │
   ▼
INDEXED
```

For deletion:

```text
INDEXED
   │
   ▼
DELETED
   │
   ▼
REMOVE FROM QDRANT
```

---

# 12. Document Versioning

Documents should be versioned.

Example:

```text
employee_handbook.pdf

Version 1
Version 2
Version 3
```

The database can maintain:

```text
document_id
current_version
```

while individual versions can contain:

```text
version_id
document_id
version_number
content_hash
file_size
modified_at
indexed_at
```

The Qdrant metadata should identify the version that produced each chunk.

Example:

```json
{
    "document_id": "doc_123",
    "document_version": 3,
    "chunk_id": "chunk_089"
}
```

This makes debugging and auditing substantially easier.

---

# 13. Handling Modified Documents

When a document changes, the system should **not simply append new chunks**.

Otherwise the vector database could contain:

```text
Old Version
+
New Version
```

and the LLM could retrieve outdated information.

Instead:

```text
Detect modification
       │
       ▼
Identify existing document_id
       │
       ▼
Delete previous indexed chunks
       │
       ▼
Parse new document
       │
       ▼
Chunk new document
       │
       ▼
Generate embeddings
       │
       ▼
Insert new chunks
```

This guarantees that the active index represents the current document.

Old versions may still be retained separately if historical search or auditing is required.

---

# 14. Handling Deleted Documents

If the scanner detects that:

```text
document.pdf
```

no longer exists, the system should identify its corresponding:

```text
document_id
```

and remove its vectors.

Example:

```text
File deleted
     │
     ▼
Change detector
     │
     ▼
document_id = 123
     │
     ▼
Delete all Qdrant points
where document_id = 123
```

The document database record should not necessarily be physically deleted.

Instead, it can be marked:

```text
status = deleted
```

This provides an audit trail.

---

# 15. Adaptive Chunking

One of the major requirements is that the system will process multiple documents with different structures.

Therefore, there should not be a single universal assumption such as:

```text
chunk_size = 500
overlap = 50
```

for every document.

Different documents have different structures.

Examples:

### Legal document

```text
Section
Subsection
Clause
Subclause
```

### Technical documentation

```text
Heading
Paragraph
Code block
Example
Explanation
```

### Financial report

```text
Heading
Paragraph
Table
Footnote
```

### Employee handbook

```text
Policy
Rule
Procedure
Exception
```

A good RAG system should preserve these structures where possible.

---

# 16. Chunking Strategy

The chunking system should therefore use a hierarchy.

Instead of immediately splitting text by character count:

```text
Document
 ↓
Pages
 ↓
Sections
 ↓
Paragraphs
 ↓
Semantic units
 ↓
Token-based limits
```

The system should attempt to create semantically meaningful chunks first.

Then token limits can be used as a safety constraint.

Conceptually:

```text
Document
   │
   ▼
Structure Detection
   │
   ├── Headings
   ├── Paragraphs
   ├── Lists
   ├── Tables
   └── Code
   │
   ▼
Semantic Grouping
   │
   ▼
Token Limit Check
   │
   ├── Small enough → keep
   │
   └── Too large → split
```

---

# 17. Adaptive Chunk Size

The system should determine chunk size based on document characteristics.

For example:

```text
Short structured policy
→ smaller semantic chunks

Technical documentation
→ section-based chunks

Long narrative document
→ paragraph/group-based chunks

Large section
→ recursively split into smaller chunks
```

However, adaptive chunking should remain bounded.

There should always be:

```text
MIN_CHUNK_SIZE
MAX_CHUNK_SIZE
```

to prevent pathological cases.

The important concept is:

> **Adaptive does not mean unlimited or completely unpredictable.**

It means the system uses document structure first and token limits second.

---

# 18. Chunk Overlap

Overlap should also not be treated as a universal fixed number.

The system should attempt to preserve context at boundaries.

For example:

```text
Chunk 1:
"Employees are entitled to annual leave..."

Chunk 2:
"Annual leave must be approved by..."
```

The overlap can preserve important transitional context.

However, excessive overlap causes:

- More embeddings
- More storage
- More retrieval duplicates
- Higher indexing cost
- Potentially redundant context

Therefore, overlap should be configurable and preferably adaptive to the structure of the document.

---

# 19. Chunk Metadata

Every chunk should contain enough metadata to trace it back to the original source.

Example:

```json
{
    "chunk_id": "chunk_00192",
    "document_id": "doc_001",
    "document_version": 4,
    "department_id": "finance",
    "file_name": "expense_policy.pdf",
    "page_number": 12,
    "section": "Travel Expenses",
    "chunk_index": 19,
    "content_hash": "abc123",
    "access_level": "department"
}
```

This metadata is critical for:

- Filtering
- Authorization
- Citations
- Debugging
- Auditing
- Document updates
- Deletion
- Source display

---

# 20. Qdrant Data Model

Initially, the system should use a shared Qdrant collection for organizational documents rather than creating a collection for each department.

Conceptually:

```text
Qdrant
│
└── company_documents
       │
       ├── Finance
       ├── HR
       ├── Engineering
       ├── Operations
       └── Other Departments
```

Department separation is achieved through payload metadata.

Example:

```json
{
    "department_id": "finance",
    "document_id": "doc_123",
    "document_version": 2,
    "chunk_id": "chunk_45",
    "access_level": "department"
}
```

---

# 21. Qdrant Vector Structure

Each point should contain:

```text
Point
│
├── Dense Vector
├── Sparse Vector
└── Payload
```

The dense vector supports semantic retrieval.

The sparse vector supports lexical/BM25-style retrieval.

The payload stores metadata.

Conceptually:

```text
                QDRANT POINT
                     │
        ┌────────────┼────────────┐
        │            │            │
        ▼            ▼            ▼
     Dense         Sparse       Payload
    Vector         Vector       Metadata
        │            │
        │            │
 Semantic Search   Keyword Search
```

---

# 22. Hybrid Retrieval

The retrieval pipeline should use two retrieval mechanisms.

## Dense retrieval

Dense embeddings are useful for semantic similarity.

For example:

Query:

```text
"What happens when an employee resigns?"
```

could retrieve:

```text
"Employees leaving the organization must complete the exit procedure..."
```

even though the wording is different.

## Sparse retrieval

BM25/sparse retrieval is useful for:

- Exact terms
- Names
- Policy numbers
- Product codes
- Technical terminology
- Acronyms
- Specific phrases

For example:

```text
"HR-POL-003"
```

may be better handled through lexical retrieval.

Therefore:

```text
Dense Search
+
Sparse Search
```

provides broader coverage.

---

# 23. Hybrid Retrieval Pipeline

The recommended pipeline is:

```text
User Query
     │
     ▼
Query Processing
     │
     ├───────────────────┐
     ▼                   ▼
Dense Retrieval      Sparse Retrieval
     │                   │
     └─────────┬─────────┘
               ▼
             Fusion
               │
               ▼
        Candidate Pool
          ~30–50
               │
               ▼
            Reranker
               │
               ▼
          Top 5–15
               │
               ▼
       Context Assembly
               │
               ▼
              LLM
```

The original architecture similarly recommends retrieving a larger candidate pool and then using reranking to improve precision.

---

# 24. Retrieval Filtering

Authorization filters must be applied **before retrieval results are passed to the LLM**.

The system should determine:

```text
Who is asking?
        │
        ▼
What department?
        │
        ▼
What roles?
        │
        ▼
What documents can they access?
        │
        ▼
Apply Qdrant filters
        │
        ▼
Retrieve only authorized chunks
```

The RAG system must never retrieve unauthorized documents and then rely on the LLM to ignore them.

---

# 25. Authorization Model

The query context should contain:

```python
{
    "user_id": "...",
    "department_id": "...",
    "roles": [...],
    "permissions": [...]
}
```

The RAG subsystem receives this information from the main application.

The RAG subsystem should not independently authenticate the user.

The main application remains the source of truth for identity.

---

# 26. Document Access Levels

The system can support several access levels.

Example:

```text
public
department
role
restricted
```

For example:

### Public

Available to all authenticated users.

### Department

Available to users in a specific department.

### Role

Available to users with specific roles.

### Restricted

Explicitly assigned users or groups only.

Example metadata:

```json
{
    "department_id": "finance",
    "access_level": "role",
    "allowed_roles": [
        "finance_manager",
        "cfo"
    ]
}
```

---

# 27. Security Boundary

Security must exist at multiple levels.

```text
Application Authorization
        │
        ▼
RAG Security Context
        │
        ▼
Qdrant Metadata Filters
        │
        ▼
Authorized Candidate Chunks
        │
        ▼
Reranker
        │
        ▼
LLM
```

This prevents unauthorized documents from entering the generation context.

---

# 28. LlamaIndex Responsibility

LlamaIndex should primarily function as the orchestration layer for the RAG subsystem.

It can coordinate:

```text
Document ingestion
      ↓
Indexing
      ↓
Retrieval
      ↓
Context
      ↓
LLM
```

The main application should not depend on LlamaIndex throughout its entire architecture.

Instead:

```text
Application
      │
      ▼
RAG Service Interface
      │
      ▼
LlamaIndex
      │
      ├── Retriever
      ├── Context
      └── LLM
```

---

# 29. RAG Service Interface

The main application should interact with a service abstraction.

Example:

```python
class RAGService:

    def answer(
        self,
        user_id,
        department_id,
        query
    ):
        ...
```

Usage:

```python
response = rag_service.answer(
    user_id=current_user.id,
    department_id=current_user.department_id,
    query=user_query
)
```

The result should contain:

```python
{
    "answer": "...",
    "sources": [...],
    "confidence": ...,
    "retrieved_documents": [...]
}
```

---

# 30. Query Processing

Before retrieval, the query processor may perform:

- Query normalization
- Spell correction
- Query classification
- Query expansion
- Department context addition
- Conversation context handling

However, query rewriting should be used carefully.

The original user query should always be preserved for auditing and debugging.

Example:

```text
Original Query
      │
      ▼
Query Processor
      │
      ├── Original query
      └── Retrieval query
```

---

# 31. Conversation Context

If the application supports conversational RAG, the system should distinguish:

```text
Conversation context
```

from:

```text
Retrieved organizational knowledge
```

For example:

User:

```text
What is the leave policy?
```

Assistant:

```text
Employees receive 20 days...
```

User:

```text
What about managers?
```

The system needs the previous question to understand "what about managers?"

However, the previous answer should not automatically be treated as authoritative knowledge.

The source of truth remains the organization's indexed documents.

---

# 32. Reranking

The reranker receives:

```text
Query
+
Candidate Chunk
```

and determines relevance.

The retrieval process therefore becomes:

```text
Dense retrieval
      +
Sparse retrieval
      ↓
Candidate pool
      ↓
Reranker
      ↓
High-quality context
```

This allows the initial retrieval stage to prioritize recall while the reranker prioritizes precision.

---

# 33. Context Assembly

After reranking, the system should construct the LLM context.

Example:

```text
QUERY:
What is the company's annual leave policy?

CONTEXT:

[Source 1]
Employee Handbook
Section: Annual Leave
Page: 18

Employees are entitled to...

[Source 2]
Leave Policy
Section: Eligibility
Page: 4

Employees who have completed...
```

The system should avoid dumping unnecessary chunks into the LLM.

The goal is:

```text
Maximum relevant information
with
Minimum unnecessary context
```

---

# 34. Source Citations

Every generated answer should be traceable to its source documents where possible.

The RAG system should return:

```text
Answer
+
Sources
```

Example:

```json
{
    "answer": "Employees are entitled to 20 days of annual leave.",
    "sources": [
        {
            "document": "Employee Handbook",
            "page": 18,
            "section": "Annual Leave"
        }
    ]
}
```

This allows the frontend to display:

```text
According to the Employee Handbook, employees are entitled to 20 days...

Sources:
Employee Handbook — Page 18
```

---

# 35. Hallucination Control

The generation layer should instruct the LLM to prioritize retrieved organizational information.

The system should distinguish between:

```text
Information supported by retrieved documents
```

and:

```text
Information not found in organizational documents
```

If the documents do not contain enough information, the system should be able to respond:

```text
"I could not find sufficient information in the organization's documents to answer this question."
```

It should not fabricate a company policy.

---

# 36. Document Processing Pipeline

The ingestion pipeline should be modular.

```text
Scanner
   │
   ▼
Parser
   │
   ▼
Normalizer
   │
   ▼
Structure Detector
   │
   ▼
Chunker
   │
   ▼
Metadata Generator
   │
   ▼
Embedding Generator
   │
   ▼
Qdrant Indexer
```

Each stage should be independently testable.

---

# 37. Supported Document Types

The system should be designed to support multiple document formats.

Potential initial formats:

```text
PDF
DOCX
TXT
MD
CSV
XLSX
PPTX
```

Additional formats can be added later.

The parser should be selected based on file type.

Example:

```text
.pdf
 ↓
PDF Parser

.docx
 ↓
DOCX Parser

.xlsx
 ↓
Spreadsheet Parser
```

---

# 38. Tables

Tables require special handling.

A financial table should not simply be flattened into meaningless text.

For example:

```text
Department | Budget | Actual | Variance
Finance    | 100000 | 95000  | 5000
```

should retain its structure.

The ingestion pipeline should therefore detect tables where possible.

The resulting representation should preserve:

- Column names
- Row relationships
- Values
- Table title
- Page number
- Section

---

# 39. Document Metadata

Document-level metadata should include:

```text
document_id
file_name
file_path
department_id
document_type
created_at
modified_at
content_hash
version
status
access_level
owner
```

Chunk-level metadata should include:

```text
chunk_id
document_id
document_version
department_id
chunk_index
page_number
section
content_hash
```

---

# 40. Database vs Qdrant

The application database and Qdrant have different responsibilities.

## Relational/Application Database

Stores:

```text
Documents
Users
Departments
Permissions
Document versions
Index status
File metadata
Processing jobs
```

## Qdrant

Stores:

```text
Dense vectors
Sparse vectors
Chunk metadata
Indexed text references
```

The relational database remains the authoritative source for document state.

Qdrant is the retrieval index.

---

# 41. Index Synchronization

The application database should track whether the Qdrant index is synchronized.

Example:

```text
document_status = indexed
index_version = 4
document_version = 4
```

If:

```text
document_version = 5
index_version = 4
```

then the system knows:

```text
Index is stale.
```

This is extremely useful for recovery.

---

# 42. Processing Jobs

Even though the system is one application, ingestion should ideally be asynchronous.

The HTTP request should not wait while a large document is embedded.

Instead:

```text
Document detected
       │
       ▼
Create ingestion job
       │
       ▼
Worker processes document
       │
       ▼
Update status
```

Example:

```text
POST /documents
        │
        ▼
202 Accepted
        │
        ▼
status = processing
```

Later:

```text
status = indexed
```

The original architecture similarly recommends asynchronous ingestion because parsing, chunking, embedding, and indexing can be resource-intensive.

---

# 43. Worker Architecture

The worker can remain inside the same deployed application initially.

Conceptually:

```text
Main Application
│
├── API
│
├── Business Logic
│
├── RAG Query
│
└── RAG Worker
        │
        ├── Parse
        ├── Chunk
        ├── Embed
        └── Index
```

The worker can later be separated if required.

---

# 44. Scheduled Scanner

A scheduler should periodically execute:

```python
scan_documents()
```

Example:

```text
Every 15 minutes
       │
       ▼
Scan directories
       │
       ▼
Compare document state
       │
       ├── New
       ├── Modified
       ├── Deleted
       └── Unchanged
```

Only changed documents should enter the expensive processing pipeline.

---

# 45. Efficient Scanning

The system should avoid reprocessing every document during every scan.

For each document:

```text
Current file hash
        vs
Stored hash
```

If:

```text
same
```

then:

```text
SKIP
```

If:

```text
different
```

then:

```text
REPROCESS
```

This dramatically reduces unnecessary embedding operations.

---

# 46. Folder-to-Department Mapping

The folder structure can optionally determine the department.

Example:

```text
documents/
├── Finance/
├── HR/
├── Engineering/
└── Operations/
```

The scanner can map:

```text
Finance → department_id = finance
HR → department_id = hr
Engineering → department_id = engineering
```

However, this should not be the only source of truth.

The system should maintain explicit document metadata in the database.

This prevents problems if a document is moved.

---

# 47. Document Moves

Suppose:

```text
Finance/policy.pdf
```

moves to:

```text
HR/policy.pdf
```

The system should detect that the document's location changed.

The document identity should ideally remain stable if the content hash indicates it is the same document.

However, the department association must be reevaluated according to the application's document ownership rules.

---

# 48. Duplicate Documents

The system should consider duplicate detection.

Example:

```text
Finance/policy.pdf
HR/policy-copy.pdf
```

Both could contain identical content.

Content hashes can detect this.

The system can maintain:

```text
content_hash
```

and identify duplicates.

Whether duplicates are indexed separately or linked to a canonical document should be a configurable business decision.

---

# 49. Failed Documents

A document should never silently disappear from the indexing process because parsing failed.

Example:

```text
document.pdf
     │
     ▼
Parsing failed
     │
     ▼
status = FAILED
     │
     ├── error_message
     ├── failed_at
     └── retry_count
```

The application administrator should be able to see failed documents.

---

# 50. Retry Mechanism

Failed jobs should support retry.

Example:

```text
Attempt 1
   ↓
Failed
   ↓
Attempt 2
   ↓
Failed
   ↓
Attempt 3
   ↓
Failed
   ↓
Permanent failure
```

The system should prevent an endlessly failing document from consuming resources.

---

# 51. RAG Configuration

The following should be configurable rather than hard-coded:

```text
Scan interval
Supported file types
Embedding model
Reranker model
LLM model
Maximum chunk size
Minimum chunk size
Chunk overlap strategy
Dense retrieval count
Sparse retrieval count
Fusion strategy
Reranking count
Final context count
```

This is particularly important because RAG quality may need tuning after evaluating real organizational documents.

---

# 52. RAG Evaluation

The system should not assume that a particular chunk size or retrieval count is automatically optimal.

Instead, RAG should be evaluated using real organizational questions.

Create a test set such as:

```text
Question
Expected source document
Expected section
Expected answer
```

Then test:

```text
Retrieval accuracy
Answer accuracy
Citation accuracy
Hallucination rate
Latency
```

Chunking and retrieval settings can then be adjusted based on actual results.

---

# 53. Recommended Initial Configuration

A reasonable initial configuration could be:

```text
Chunking:
    Structure-first
    Token limit enforced
    Moderate overlap

Dense retrieval:
    ~20–30 candidates

Sparse retrieval:
    ~20–30 candidates

Fusion:
    RRF or equivalent

Reranking:
    ~30–50 combined candidates
    Reduce to ~5–15 chunks

Generation:
    Only use retrieved authorized context
```

These are starting points rather than permanent values.

The actual optimal values should be determined through evaluation.

---

# 54. Complete Query Flow

A user asks:

```text
"What is the company's annual leave policy?"
```

The complete flow is:

```text
USER
 │
 ▼
MAIN APPLICATION
 │
 ├── Authenticate user
 ├── Determine department
 ├── Determine role
 └── Determine permissions
 │
 ▼
RAG SERVICE
 │
 ▼
QUERY PROCESSOR
 │
 ▼
SECURITY FILTER
 │
 ▼
QDRANT
 │
 ├── Dense Search
 │
 └── Sparse Search
 │
 ▼
FUSION
 │
 ▼
Candidate Pool
 │
 ▼
RERANKER
 │
 ▼
Top Relevant Chunks
 │
 ▼
CONTEXT BUILDER
 │
 ▼
LLM
 │
 ▼
ANSWER + SOURCES
 │
 ▼
MAIN APPLICATION
 │
 ▼
USER
```

---

# 55. Complete Document Flow

Suppose:

```text
Finance/expense_policy.pdf
```

is added.

The system performs:

```text
Scanner
   │
   ▼
New file detected
   │
   ▼
Create document record
   │
   ▼
Create ingestion job
   │
   ▼
Parser
   │
   ▼
Normalize document
   │
   ▼
Detect structure
   │
   ▼
Adaptive chunking
   │
   ▼
Generate metadata
   │
   ▼
Generate embeddings
   │
   ▼
Create Qdrant points
   │
   ▼
Index
   │
   ▼
document.status = INDEXED
```

---

# 56. Complete Document Update Flow

Suppose the Finance policy changes.

```text
Scanner
   │
   ▼
Hash changed
   │
   ▼
Document identified
   │
   ▼
Create new version
   │
   ▼
Remove old active vectors
   │
   ▼
Parse new version
   │
   ▼
Chunk
   │
   ▼
Embed
   │
   ▼
Index
   │
   ▼
Mark version active
```

---

# 57. Complete Document Deletion Flow

```text
Scanner
   │
   ▼
Previously indexed file missing
   │
   ▼
Document marked deleted
   │
   ▼
Find document_id
   │
   ▼
Delete associated Qdrant points
   │
   ▼
Update document state
```

---

# 58. Main Application Responsibilities

The main application owns:

```text
Users
Departments
Roles
Permissions
Authentication
Authorization
Documents
Document ownership
Document metadata
File storage
Business workflows
```

It should expose a clean interface to RAG.

---

# 59. RAG Responsibilities

The RAG subsystem owns:

```text
Document parsing
Chunking
Embedding
Indexing
Retrieval
Hybrid search
Fusion
Reranking
Context construction
LLM interaction
Source extraction
Index synchronization
```

---

# 60. What RAG Should NOT Own

RAG should not become responsible for:

```text
User authentication
User registration
Password management
Department creation
Role management
Business transactions
Payroll logic
HR workflows
Financial transactions
```

Those belong to the main application.

---

# 61. Failure Isolation

Although RAG is part of the same application, its failure should not bring down unrelated application functionality.

For example:

```text
Qdrant unavailable
```

should not necessarily prevent:

```text
User login
Department management
Document upload
Other business functionality
```

The RAG subsystem should fail gracefully.

Example:

```text
RAG unavailable

→ Return controlled error
→ Log failure
→ Continue serving unrelated application functionality
```

---

# 62. Observability

The RAG subsystem should log important events.

Examples:

```text
Document discovered
Document changed
Document indexed
Document deleted
Embedding generation failed
Qdrant indexing failed
Query received
Retrieval completed
Reranking completed
LLM generation completed
```

For queries, useful metrics include:

```text
query_latency
retrieval_latency
reranking_latency
generation_latency
total_latency
number_of_candidates
number_of_final_chunks
```

---

# 63. RAG Metrics

Important metrics include:

### Ingestion

```text
documents_processed
documents_failed
average_processing_time
chunks_generated
embedding_time
indexing_time
```

### Retrieval

```text
retrieval_latency
candidate_count
reranking_latency
final_context_count
```

### Generation

```text
LLM latency
token usage
answer generation failures
```

### Quality

```text
retrieval precision
retrieval recall
citation accuracy
answer correctness
hallucination rate
```

---

# 64. Security Logging

The system should log enough information to audit access without unnecessarily storing sensitive query content.

Useful fields:

```text
user_id
department_id
timestamp
query_id
retrieved_document_ids
response_id
```

Depending on organizational policy, query text and generated responses may require additional protection.

---

# 65. Performance Considerations

The expensive operations are generally:

```text
Embedding generation
Vector search
Reranking
LLM generation
```

rather than the internal Python function calls between application modules.

Therefore, the architecture should focus optimization efforts on those operations.

This is consistent with the original architectural reasoning.

---

# 66. Caching

The RAG subsystem may eventually implement caching.

Potential cache candidates:

```text
Repeated queries
Embedding results
Document parsing results
Frequently accessed documents
```

However, caching must respect document versions and permissions.

A cached response should not be returned simply because the query string matches.

The cache key may need to include:

```text
user permissions
department
document version state
query
```

---

# 67. Concurrency

The ingestion system should prevent multiple workers from simultaneously indexing the same document version.

Example:

```text
Document A
    │
    ├── Worker 1 → processing
    │
    └── Worker 2 → should not process simultaneously
```

A processing lock or job status mechanism should be used.

---

# 68. Race Conditions

A potential race condition:

```text
Scanner detects document version 2
        │
        ▼
Worker starts processing
        │
        ▼
Document changes to version 3
```

The system should ensure that version 2 does not overwrite version 3.

Each ingestion job should therefore carry:

```text
document_id
document_version
content_hash
```

Before committing the final index, the worker should verify that the version is still current.

---

# 69. Index Consistency

The system should follow this principle:

> The application database is the source of truth; Qdrant is a derived retrieval index.

If Qdrant becomes unavailable:

```text
Database:
document_version = 5
index_version = 4
```

the system knows that indexing needs to resume.

This makes the indexing process recoverable.

---

# 70. Recovery After Application Restart

After restart:

```text
Application starts
       │
       ▼
Check pending jobs
       │
       ▼
Resume failed/incomplete jobs
       │
       ▼
Run document synchronization
       │
       ▼
Verify index state
```

The system should not assume that the previous process completed successfully.

---

# 71. Initial Deployment Architecture

The recommended initial architecture is:

```text
                    APPLICATION SERVER
                          │
         ┌────────────────┼────────────────┐
         │                │                │
         ▼                ▼                ▼
      Main API        RAG Query       RAG Worker
         │                │                │
         │                │                │
         └────────────────┼────────────────┘
                          │
                          ▼
                       QDRANT
```

This is still one application deployment.

RAG is logically separated internally.

---

# 72. Future Scaling Architecture

If RAG eventually becomes resource-intensive, the architecture should allow:

```text
                   MAIN APPLICATION
                         │
                         ▼
                    RAG Interface
                         │
                         │ HTTP/gRPC
                         ▼
                     RAG SERVICE
                         │
          ┌──────────────┼──────────────┐
          ▼              ▼              ▼
       Qdrant        Reranker        LLM
                         │
                         ▼
                   Embedding Model
```

The important point is that this is a **future optimization**, not the initial architecture.

---

# 73. Recommended Development Phases

## Phase 1 — RAG Core

Implement:

```text
RAG module
Document parser
Chunker
Embedding
Qdrant
Dense retrieval
LLM
```

## Phase 2 — Hybrid Retrieval

Add:

```text
Sparse retrieval
Fusion
Reranking
```

## Phase 3 — Department Security

Add:

```text
Department metadata
Role filters
Document permissions
Pre-retrieval authorization
```

## Phase 4 — Automated Synchronization

Add:

```text
Folder scanner
Hash detection
New document detection
Modified document detection
Deleted document detection
```

## Phase 5 — Production Reliability

Add:

```text
Async jobs
Retry mechanism
Logging
Metrics
Monitoring
Versioning
Recovery
```

## Phase 6 — RAG Evaluation

Create:

```text
Question dataset
Expected sources
Expected answers
Retrieval evaluation
Generation evaluation
```

---

# 74. Recommended Project Structure

A possible overall application structure:

```text
application/
│
├── auth/
├── users/
├── departments/
├── permissions/
├── documents/
├── business_logic/
│
├── rag/
│   │
│   ├── config/
│   │
│   ├── ingestion/
│   │   ├── scanner.py
│   │   ├── parser.py
│   │   ├── normalizer.py
│   │   ├── chunker.py
│   │   ├── embedder.py
│   │   └── indexer.py
│   │
│   ├── synchronization/
│   │   ├── detector.py
│   │   └── manager.py
│   │
│   ├── retrieval/
│   │   ├── dense.py
│   │   ├── sparse.py
│   │   ├── fusion.py
│   │   └── retriever.py
│   │
│   ├── reranking/
│   │   └── reranker.py
│   │
│   ├── generation/
│   │   ├── prompts.py
│   │   ├── context.py
│   │   └── generator.py
│   │
│   ├── security/
│   │   └── filters.py
│   │
│   ├── citations/
│   │   └── sources.py
│   │
│   └── service.py
│
├── workers/
│   └── rag_worker.py
│
└── main.py
```

---

# 75. Core Design Principle for Claude

When implementing this architecture, Claude should follow the following principle:

```text
DO NOT build RAG as random utility functions
inside the main application.

DO NOT build RAG as a separate microservice initially.

BUILD RAG as a clean, self-contained subsystem
inside the main application.
```

The subsystem should expose clear interfaces.

For example:

```python
rag_service.answer(...)
rag_service.search(...)
rag_service.ingest(...)
rag_service.sync(...)
```

The internal implementation can change without affecting the rest of the application.

---

# 76. Important Architectural Decision: Scanning vs Upload Trigger

The application should support two possible ingestion triggers.

### Trigger 1 — Scheduled synchronization

```text
Scheduler
   ↓
Scan folders
   ↓
Detect changes
```

### Trigger 2 — Explicit document upload

```text
User/Admin uploads document
   ↓
Document registered
   ↓
Ingestion job
```

Both triggers should eventually converge into the same ingestion pipeline:

```text
             ┌───────────────┐
             │ Folder Scanner│
             └───────┬───────┘
                     │
             ┌───────▼────────┐
             │                │
             │ Change Manager │
             │                │
             └───────┬────────┘
                     │
                     │
Upload ──────────────┤
                     ▼
               Ingestion Job
                     │
                     ▼
              Processing Pipeline
```

This avoids having two completely different document-processing implementations.

---

# 77. Final Architecture

The final recommended architecture is:

```text
                           COMPANY APPLICATION
                                    │
       ┌────────────────────────────┼────────────────────────────┐
       │                            │                            │
       ▼                            ▼                            ▼
 Authentication                Departments                 Business Logic
 Users                          Roles                       Other Modules
 Permissions                    Permissions
       │                            │
       └────────────────────────────┼────────────────────────────┐
                                    │                            │
                                    ▼                            ▼
                              RAG QUERY                    DOCUMENT MANAGEMENT
                                    │                            │
                                    ▼                            ▼
                           ┌─────────────────────────────────────────┐
                           │              RAG SUBSYSTEM              │
                           │                                         │
                           │ ┌─────────────────────────────────────┐ │
                           │ │ QUERY PIPELINE                      │ │
                           │ │                                     │ │
                           │ │ Query Processing                    │ │
                           │ │ Authorization Filter                │ │
                           │ │ Dense Retrieval                     │ │
                           │ │ Sparse Retrieval                    │ │
                           │ │ Fusion                               │ │
                           │ │ Reranking                           │ │
                           │ │ Context Assembly                    │ │
                           │ │ LLM Generation                      │ │
                           │ │ Source/Citation Generation          │ │
                           │ └─────────────────────────────────────┘ │
                           │                                         │
                           │ ┌─────────────────────────────────────┐ │
                           │ │ INGESTION PIPELINE                  │ │
                           │ │                                     │ │
                           │ │ Folder Scanner                      │ │
                           │ │ Change Detection                    │ │
                           │ │ Document Parser                     │ │
                           │ │ Normalization                       │ │
                           │ │ Structure Detection                 │ │
                           │ │ Adaptive Chunking                   │ │
                           │ │ Metadata Generation                 │ │
                           │ │ Embeddings                          │ │
                           │ │ Indexing                             │ │
                           │ └─────────────────────────────────────┘ │
                           │                                         │
                           │ ┌─────────────────────────────────────┐ │
                           │ │ SYNCHRONIZATION                     │ │
                           │ │                                     │ │
                           │ │ New Documents                       │ │
                           │ │ Modified Documents                  │ │
                           │ │ Deleted Documents                   │ │
                           │ │ Document Versions                   │ │
                           │ │ Index State                         │ │
                           │ │ Retry / Recovery                    │ │
                           │ └─────────────────────────────────────┘ │
                           └───────────────────┬─────────────────────┘
                                               │
                                               ▼
                                      ┌─────────────────┐
                                      │     QDRANT      │
                                      │                 │
                                      │ Dense Vectors   │
                                      │ Sparse Vectors  │
                                      │ Chunk Metadata  │
                                      └─────────────────┘
```

---

# 78. Final Architectural Decisions

The following decisions should be treated as the baseline architecture.

| Area | Decision |
|---|---|
| Deployment | RAG remains inside the main application |
| Logical architecture | RAG is a standalone subsystem |
| Organization model | One company |
| Department model | Multiple departments |
| Multi-tenancy | Not required |
| Vector DB | Qdrant |
| RAG framework | LlamaIndex |
| Retrieval | Hybrid dense + sparse |
| Fusion | RRF or equivalent |
| Reranking | Yes |
| Chunking | Adaptive/structure-aware |
| Chunk overlap | Adaptive/configurable |
| Document discovery | Scheduled folder scanning |
| Change detection | Content hashing + metadata |
| Document updates | Re-index changed versions |
| Document deletion | Remove indexed chunks |
| Document versioning | Supported |
| Ingestion | Asynchronous where practical |
| Authorization | Main application owns authorization |
| Retrieval filtering | Before candidate results reach LLM |
| Document metadata | Stored in application DB + Qdrant payload |
| Index state | Tracked separately from document state |
| Source citations | Supported |
| Error handling | Retry + failed state |
| Future scaling | RAG can later become a separate service |

---

# 79. Most Important Design Rule

The architecture should be built around the following principle:

> **The RAG subsystem should be independent in design, but not independent in deployment.**

This gives the project a clean architecture today without prematurely introducing microservice complexity.

The second important principle is:

> **The document index is a continuously synchronized representation of the organization's current knowledge, not a one-time database populated during application setup.**

Therefore:

```text
Documents
   ↓
Scanner
   ↓
Change Detection
   ↓
Ingestion
   ↓
Qdrant
```

is a continuous lifecycle.

And:

```text
User
 ↓
Authorization
 ↓
Hybrid Retrieval
 ↓
Reranking
 ↓
Context
 ↓
LLM
```

is the query lifecycle.

Keeping these two lifecycles separate is one of the most important architectural decisions in the system.

---

# 80. Guidance for Implementation with Claude

When providing this architecture to Claude, Claude should be asked to treat this document as an **architectural update**, rather than simply adding another feature to the existing RAG implementation.

Claude should specifically review the existing implementation and identify:

1. Which parts already match this architecture.
2. Which parts need restructuring.
3. Which modules should be extracted into the RAG subsystem.
4. Which existing database tables need modification.
5. How document metadata should be represented.
6. How Qdrant payloads should be structured.
7. How the scanner should detect additions, modifications, deletions, and moves.
8. How adaptive chunking should be implemented.
9. How document versions should be tracked.
10. How authorization should be passed into retrieval.
11. How hybrid retrieval should be implemented.
12. How reranking should be integrated.
13. How asynchronous ingestion should work.
14. How failed ingestion jobs should be retried.
15. How the system should recover after restart.
16. How RAG quality should be evaluated.
17. Which architectural decisions should remain configurable.
18. Which components should have unit and integration tests.

Claude should **not blindly implement every recommendation as a hard-coded rule**. In particular, chunk sizes, overlap, retrieval counts, reranking thresholds, and scan intervals should be configurable and evaluated against the actual document corpus.

The ultimate goal is a RAG subsystem that can evolve independently while remaining part of the same application deployment.