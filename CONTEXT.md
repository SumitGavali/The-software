# RFQ Intelligence Desk --- CONTEXT

Canonical product specification for the repository. Read this before
changing code. The product is a complete, integrated, review-first
pre-quotation intelligence workspace for small and mid-sized custom
manufacturers, initially sheet-metal fabrication, precision machining,
metal enclosures and similar job shops.

## Product promise

Receive a customer's RFQ package (email, PDF/scanned drawings, Excel/CSV
part list, specifications and revisions), structure the information,
identify missing requirements and contradictions, flag requirements that
may affect cost or delivery, compare drawing revisions, and recall
similar historical quotes. An authorised human reviews the evidence and
makes every decision before the RFQ is marked ready for quotation.

**Positioning:** Catch missing information, document conflicts and
costly requirements before quoting, so estimators spend time pricing
instead of hunting. The system shows evidence; the estimator confirms.

**Not this:** automatic pricing/quotation, ERP, CAD/CAM, geometry-based
costing, customer-facing instant quote portal, autonomous agent or
generic document chatbot.

## Users

-   Estimator / Quotation Engineer: daily user; creates RFQs, uploads
    documents, reviews extracted fields and findings, resolves them,
    searches historical quotes and exports.
-   Quotation Manager / Head of Estimation: assigns work, configures
    checklists/rules, reviews blocking issues and audit history.
-   Inside-Sales / Sales Coordinator: creates RFQs, attaches
    emails/files, tracks missing details and prepares clarification
    drafts.
-   Operations / Quality Manager: reviews inspection, certification,
    process and revision requirements.
-   Organisation Admin / Owner: manages users, roles, customers,
    settings, retention and imports.

Roles: `org_admin`, `manager`, `estimator`, `sales_coordinator`,
optional read-only `viewer`. Enforce organisation-level tenant isolation
in every query, service and file operation. Never trust organisation IDs
supplied by the browser.

## User workflow

1.  Sign in and select organisation.
2.  Create RFQ: customer, customer RFQ reference, received/due dates,
    process, priority, owner and notes.
3.  Upload email (`.eml`, `.msg` where supported), PDF (text or
    scanned), XLSX, CSV and images. Preserve original files and hash
    them.
4.  Process asynchronously; show
    queued/processing/completed/needs-attention/failed status.
5.  Parse text/tables/pages and OCR scanned pages where configured.
    Preserve page/sheet/cell/region and exact excerpt evidence.
6.  F1 extracts candidate fields and part rows. Candidates are never
    auto-confirmed.
7.  F2 checks organisation/process-specific checklist and creates gaps
    plus editable clarification email draft. Never send email.
8.  F3 compares values across sources, shows conflicts side by side and
    requires human resolution. Unresolved critical conflicts block
    Ready.
9.  F5 flags requirements that may affect cost/process/quality/delivery;
    source-linked and configurable. No price calculation.
10. F4 compares drawing revisions, highlights text and visual changes,
    creates annotated report and requires affected flags to be
    re-reviewed.
11. F6 searches organisation-owned historical quote data imported from
    Excel/CSV and supported PDF layouts; returns ranked matches with
    reasons. Never recommends a current price.
12. Estimator confirms/edits/dismisses/resolves findings; all actions
    are audited.
13. Mark `ready_for_quotation` only when required checks are complete
    and blocking conflicts resolved. Any manager override must require
    permission and a reason and be audited.
14. Export reviewed Excel/PDF handoff and clarification draft. Export
    reflects persisted backend state and labels unresolved items.

## Six required features

### F1 --- RFQ Package Intake with evidence-linked extraction

Inputs: email, PDF, scanned PDF, XLSX/CSV, image attachments. Extract
customer/RFQ refs, dates, part number, description, revision,
quantity/quantity breaks, material/grade, thickness, finish/coating,
tolerance, standards, delivery, certification/inspection/packing and
special notes. Output part-wise structured RFQ and candidate fields with
confidence and source references. Unknown is null/not found, never
guessed. Preserve multiple candidates if sources disagree. Evidence
includes document, page/sheet/cell/region and exact excerpt where
possible. OCR uncertainty visible. No CAD geometry interpretation.

### F2 --- Missing-Information Gap Detector with clarification draft

Organisation-editable checklists by process (sheet metal, turning,
machining, enclosure). Items are required, conditional or optional with
condition, severity and explanation. Output gaps per RFQ/part, checklist
status and editable clarification email draft. Conditional items only
apply when their condition is true. Distinguish absent from
unreadable/uncertain. Allow not-applicable with reason.

### F3 --- Cross-Document Conflict Guard

Compare part number, revision, quantity, material, thickness, finish,
delivery and configured fields across
email/drawing/spreadsheet/specification. Preserve original strings and
normalised values. Use configurable validated aliases (e.g. SS304/AISI
304/1.4301 only when configured); avoid false conflicts. Show values and
sources side by side. Store severity, resolution, chosen value and
reason. No silent source precedence. Unresolved critical conflicts block
Ready.

### F4 --- Drawing Revision Change Report

Compare two versions of same drawing, PDF vector/text and raster scans;
optional DXF only if reliably supported. Detect revision label changes,
added/removed/modified text and visual difference regions. Align pages
before visual diff. Generate annotated PDF and structured change list
with page/region evidence. Link changes to affected fields/flags and
require re-review. DWG/3D CAD and dimensional interpretation are out of
scope. Disclose scan/rotation/scale/alignment uncertainty.

### F5 --- Cost-Driver and Special-Requirement Flags

Configurable rules and deterministic patterns for tight tolerances/GD&T,
material certificates, inspection/FAI reports,
coatings/anodising/plating, special packing, quantity breaks, outside
processing, standards and delivery constraints. Each flag cites source.
User can confirm, dismiss with reason or add caveat. Re-evaluate after
revision changes. Never calculate price, margin or cycle time.

### F6 --- Similar-Quote Recall

Import historical quote records supplied by organisation from XLSX/CSV
and supported PDF layouts, with mapping preview and user confirmation.
Store quote
reference/date/customer/part/description/material/process/quantity/recorded
price and currency/outcome/assumptions if provided. Search exact part
number, normalised part number/revision suffix, then text/attribute
similarity. Lightweight CPU embedding is optional; deterministic search
must work without paid API. Return top matches with reasons and original
recorded price; warn prices may be stale. Never suggest or copy a price
into a new quote.

## Shared platform (mandatory)

Organisation/user/role management; customer directory; RFQ
workspace/search/filters/assignment; document library; source evidence
viewer; review checklist; confirm/edit/dismiss/resolve actions;
append-only audit trail; configurable checklists and cost-driver rules;
historical quote import; Excel/PDF exports; editable clarification
drafts; processing queue/retry/progress; notifications; validation,
pagination, useful empty/error states; secure tenant isolation.

## Lifecycle

`draft` → `uploaded` → `processing` → `review_required` → `in_review` →
`blocked` or `ready_for_quotation` → `archived`. Processing state must
be separate from business review state. Ready means reviewed RFQ
handoff, not quote approval.

## Technical architecture

Modular monolith; no microservices. Backend: Python 3.11+, FastAPI,
Pydantic v2, SQLAlchemy 2.x, Alembic; PostgreSQL production, SQLite
local/tests; background worker abstraction (RQ/Celery only if
justified); PyMuPDF/pdfplumber, openpyxl, Python email parser,
extract-msg if available, Tesseract/PaddleOCR CPU, OpenCV/scikit-image;
deterministic rules first; optional local model adapter only; local file
storage behind storage interface and S3-compatible adapter later;
structured logs, health checks, OpenAPI. Frontend: React + TypeScript +
Vite, Tailwind custom design system, TanStack Query, React Hook Form +
Zod, accessible primitives, PDF viewer with evidence navigation.
Runtime: developer laptop 8 GB RAM/no GPU. Queue OCR/embedding jobs,
small batches, CPU-friendly. No large model or paid LLM API requirement.

## Core entities

Organisation, User, Membership/Role, Customer, Enquiry/RFQ,
SourceDocument, DocumentPage/ExtractedContent, Part, PartRevision,
ExtractedField, EvidenceReference, ChecklistTemplate/Item, GapFinding,
ConflictFinding, CostDriverRule/Flag, RevisionComparison/ChangeItem,
HistoricalQuote/Line, SimilarityMatch, ReviewDecision/AuditEvent,
ProcessingJob, ExportJob. Every tenant-owned record has organisation
scope. Store money as Decimal + currency. Preserve raw and normalised
values separately.

## Quality and acceptance criteria

These are internal proposed test targets, not industry benchmarks: - F1:
target \>=90% field accuracy for part number/revision/quantity/material
on labelled digital-PDF test set; every extracted value has evidence; no
auto-confirm. - F2: labelled missing required items detected; complete
package produces no false gaps; conditional rules tested. - F3: planted
conflicts detected; equivalent aliases do not conflict; unresolved
critical conflicts block Ready. - F4: supported vector PDF text changes
match labelled test; scans expose uncertainty. - F5: every flag
source-linked; confirm/dismiss/caveat works; no pricing. - F6: known
matches appear in top five; no-match says no reliable match. - Platform:
audit every review action; export matches saved state; cross-tenant
access denied; unauthorised users cannot approve. Test positive,
negative, edge, permission and tenant-isolation cases.

## Security

Drawings and quotations are confidential. Enforce tenant isolation and
RBAC on every endpoint. Validate file type/content/size, safe filenames,
path traversal, unsafe archives. Store files outside public root;
authenticated downloads. Do not log document contents/secrets. Encrypt
network and backups in deployment. Retention/deletion controls and
audit. No external LLM/OCR data transfer by default; explicit opt-in if
ever added. Never train on customer files.

## Explicit exclusions

No automatic price/quote/margin/cycle-time; no quote approval or
automatic email sending; no geometry costing/nesting/CAD-CAM; no DWG/3D
parsing; no ERP inventory/scheduling/invoicing; no customer
instant-quote portal; no generic chatbot/summariser; no win/loss
dashboard; no mandatory paid LLM API; no WhatsApp automation.

## Interface principles

Industrial operations software, not generic AI UI. Persistent nav:
Dashboard, RFQs, Customers, Quote History, Checklists & Rules, Reports,
Users & Settings. Calm neutral surfaces, readable dense tables, clear
status/severity, split-pane document review, source evidence,
keyboard-friendly workflow. Avoid gradients, AI sparkle icons,
chat-first layout, oversized cards/whitespace, fake metrics, decorative
animations and dead buttons. Make next action obvious.

## Commercial context

Target manufacturers with repeated custom RFQs and an
estimator/quotation team. Buyer: Head of Estimation/Quotation Manager;
approver may be Operations Manager or MD/Owner. A research hypothesis
proposed ₹15,000--₹25,000 for a 60-day paid pilot and
₹6,000--₹12,000/month afterwards. These prices and Indian willingness to
pay are unvalidated. Prove value using customer RFQs and measured review
time, confirmed gaps/conflicts/flags and useful historical matches.

## Copilot engineering rules

Inspect repo first; preserve working code; propose architecture/ERD/API
plan; implement in phases; schema/migrations before feature routes; real
persistent APIs; no mock results outside labelled demo mode; source
evidence for every finding; never guess or auto-resolve; tests for edge
cases and tenant boundaries; run lint/typecheck/tests; maintain README,
`.env.example`, migrations, demo fixtures and Windows setup; disclose
unsupported capabilities instead of faking; ask before paid services,
external data transfer, scope changes or destructive edits.
