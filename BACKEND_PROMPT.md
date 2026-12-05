# Copilot Prompt --- Complete RFQ Intelligence Desk Backend

Act as a senior Python/FastAPI architect. Read `/CONTEXT.md` completely;
it is the binding product contract. Build a complete, tested,
production-minded modular-monolith backend for all six RFQ Intelligence
Desk features plus shared platform. Do not stop at scaffolding or create
mock endpoints.

## First response and working method

Inspect the existing repository, preserve working code, identify current
stack and tests. Before editing, report repository assessment,
architecture, module boundaries, ERD, API route plan, processing
sequence and phased checklist. Then implement all phases, running tests
and fixing failures after each. Do not ask the user to manually fill in
obvious implementation details. Ask before destructive changes, paid
services or external data transfer.

## Stack

Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic. PostgreSQL
production; SQLite local/tests. PyMuPDF/pdfplumber, openpyxl, email
parser, optional extract-msg, CPU OCR via Tesseract/PaddleOCR,
OpenCV/scikit-image for revision comparison. Background worker
abstraction; choose lightweight queue suitable for 8GB Windows laptop.
Deterministic extraction/rules first; no paid LLM dependency. Optional
local-model adapters must be isolated and nonessential.

## Modules

auth/organisations/users, customers, rfqs, documents/ingestion/parsers,
extraction, checklists/gaps, conflicts, cost_drivers, revisions,
quote_history/similarity, reviews/audit, exports, jobs, common
config/errors/permissions/storage.

## Data model

Implement migrations for Organisation, User, Membership/Role, Customer,
Enquiry/RFQ, SourceDocument, DocumentPage/ExtractedContent, Part,
PartRevision, ExtractedField, EvidenceReference, ChecklistTemplate/Item,
GapFinding, ConflictFinding, CostDriverRule/Flag,
RevisionComparison/ChangeItem, HistoricalQuote/Line, SimilarityMatch,
ReviewDecision/AuditEvent, ProcessingJob, ExportJob. UUIDs, timestamps,
foreign keys, indexes, organisation_id on all tenant data. Money
Decimal+currency. Preserve raw and normalised values separately.
Evidence schema: document, page, sheet, cell/range, bounding box, exact
excerpt, method, confidence.

## Security

Implement authentication compatible with repo; secure password hashing;
derive organisation from authenticated membership, never client input.
Enforce RBAC and tenant scope in every query/service/file endpoint.
Authenticated file access, safe paths, file type/content/size
validation, archive safety, no public file paths, no sensitive document
logging. Test cross-tenant read/write/download/export denial.
Append-only audit log.

## API

Use `/api/v1`, typed Pydantic schemas, consistent errors,
pagination/filter/sort. Provide auth/login/refresh/logout/me;
organisation/users/roles; customer CRUD; RFQ
CRUD/assignment/search/status/detail; upload/list/preview/download
documents; processing job status/retry; checklist/rule CRUD; historical
quote import/mapping; review actions; exports; health/readiness/version.
Generate OpenAPI.

### F1 --- intake and evidence extraction

Accept PDF, scanned PDF, XLSX, CSV, EML, MSG where supported, and common
images. Store original immutable file and SHA-256. Parse text/tables and
email attachments. OCR scanned pages only when configured; report OCR
missing/low quality explicitly. Extract part number, description,
revision, quantity/quantity breaks, material, thickness, finish,
tolerance, delivery, standards, certificates, inspection, packing and
special notes. Persist candidate fields, confidence and exact
provenance. No guessed values, no auto-confirmation, preserve multiple
source candidates when they disagree. Idempotent jobs and duplicate
detection.

### F2 --- gap detector

Organisation-specific templates by process;
required/conditional/optional items, safe condition evaluator (never
eval arbitrary Python), severity and explanation. Run per RFQ/part.
Distinguish missing, present, conditional-not-applicable, unreadable and
needs-review. Editable clarification email draft only; never send.
Not-applicable decisions require reason and audit.

### F3 --- conflict guard

Compare candidate values across email/drawing/spreadsheet/specs for part
number, revision, quantity, material, thickness, finish, delivery and
configured fields. Normalisation dictionary preserves original strings
and avoids false conflicts for explicitly configured aliases.
Side-by-side candidate values with evidence, severity, resolution,
chosen value and reason. No silent precedence. Optimistic
concurrency/version checks. Unresolved critical conflicts block Ready.

### F5 --- cost-driver flags

Organisation-specific rules: category, patterns/keywords, safe regex,
severity, process applicability, caveat template, enabled/version.
Detect tolerance/GD&T, certificates, inspection/FAI, coatings, packing,
quantity breaks, outside processing, standards and delivery constraints.
Every flag cites source. Confirm/dismiss/add caveat; audit. Recompute
after revisions and mark stale. Never calculate price/margin/cycle time.

### F4 --- drawing revision comparison

Compare two PDF revisions for same part. Extract added/removed/changed
text and revision labels. Align page images with OpenCV before visual
diff. Generate annotated PDF and change regions with page/bbox and
confidence/quality. Handle rotations, scaling, page-count mismatch and
poor scans with manual-review warnings. Link changes to fields and
flags; affected flags require re-review. DWG/3D CAD and dimensional
interpretation out of scope.

### F6 --- historical quote recall

Import organisation's Excel/CSV and supported PDF history with column
mapping preview and confirmation. Store quote
ref/date/customer/part/description/material/process/quantity/recorded
price/currency/outcome/assumptions as provided. Search exact part
number, normalised revision suffix, then lexical/attribute similarity.
Optional small CPU embedding adapter only; no large model auto-download.
Return ranked matches and reasons; no reliable match when threshold not
met. Clearly mark historical price as reference only. Never recommend or
copy price into new quote.

### Review, readiness and exports

Generic confirm/edit/dismiss/resolve endpoints with
actor/time/before-after/reason/target; immutable audit. A single
readiness domain service powers UI/status/export. Ready only when
required checks complete and blocking conflicts resolved; manager
override, if implemented, requires permission/reason and audit.
Excel/PDF handoff includes RFQ, parts, confirmed/unconfirmed fields,
evidence, gaps, conflicts, flags, revision changes, historical
references and audit summary. Export current persisted state.
Clarification draft copy/download only.

## Pipeline

Validate/store/hash → parse → OCR if configured → extract
candidates/evidence → build parts/revisions → run gaps/conflicts/flags →
compare revisions when requested → similar-quote search → recompute
readiness → record job outcome. Jobs must be asynchronous, idempotent,
retryable and observable. Processing status is separate from RFQ review
status.

## Tests

Create labelled synthetic corpus and pytest tests for mixed
email/PDF/XLSX, quantity conflict, revision mismatch, missing
thickness/finish/delivery, conditional checklist, SS304/AISI304 alias,
certificate/FAI flags, changed coating note, rotated/low-quality scan,
exact/revision-suffix/description/no historical match,
corrupt/empty/oversized/unsupported files, duplicate uploads, retry,
cross-tenant access, role denial, immutable audit, export after edits,
Ready blocking/resolution. Test all six features end-to-end.

## Deliverables

Working backend, migrations, `.env.example`, dependency file, seed
script with labelled demo organisation/data, synthetic fixture
generator, tests, README with Windows PowerShell
setup/venv/database/migrations/worker/OCR/run/test/troubleshooting,
endpoint inventory. No secrets in repo.

## Completion gate

Do not claim complete unless migrations run from empty DB;
upload→process→review→resolve→Ready→export works; revision comparison
generates a real report for supported PDFs; quote import→similarity
works; all six feature paths are tested; tenant isolation passes; no
pricing/auto-approval/auto-email exists; report exact test and
static-check results.

Start by inspecting the repository, then implement the whole backend in
verified phases. Do not stop after the plan.
