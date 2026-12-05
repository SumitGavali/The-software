# Copilot Prompt --- Complete RFQ Intelligence Desk Frontend

Act as a senior product designer and React/TypeScript engineer. Read
`/CONTEXT.md` and backend OpenAPI before coding. Build a complete, real
manufacturing workflow application for estimators---not a generic AI
dashboard, chat UI, landing page or static prototype.

## First steps

Inspect repo, package manager, routes, components, styles and API
contracts. Preserve existing working code. Report information
architecture, page map, design tokens, component plan and phases. Then
implement and verify. No mock results in normal mode, fake metrics, dead
buttons or placeholder pages. Demo fixtures must be explicitly labelled
Demo Data.

## Stack

React + TypeScript + Vite, Tailwind custom design system, React Router,
TanStack Query, React Hook Form + Zod, accessible primitives
(Radix/shadcn if appropriate), robust PDF.js/react-pdf viewer with page
navigation and evidence highlighting. Keep dependencies lean.

## Visual design: industrial operations software

Make it precise, calm, information-dense, legible and fast to scan.
Neutral light workspace, white/off-white panels, charcoal/slate text,
subtle borders and restrained navy/steel-blue accent. Green only for
ready/completed, amber for needs-review/warning, red for
blocking/critical, grey neutral. Use compact readable tables, clear
labels, split panes, stable layout, sticky headers, predictable actions,
keyboard access and accessible contrast.

Avoid gradients, purple AI styling, sparkle icons, chat-first layout,
glassmorphism, giant hero cards, excessive rounded cards, oversized
whitespace, decorative animations, fake charts/KPIs and nonfunctional
buttons. Do not use AI marketing language. Explain findings in
manufacturing terms.

## App shell

Persistent sidebar: Dashboard, RFQ Workspace, Customers, Historical
Quotes, Checklists & Rules, Reports, Users & Settings. Top bar:
organisation, global search, processing indicator, notifications, user
menu. Role-aware navigation, protected routes, breadcrumbs and RFQ
reference context.

## Required screens

1.  **Authentication:** sign in/out, current user, clear validation;
    follow backend auth strategy.
2.  **Dashboard:** real counts for RFQs needing review, blocked, ready,
    failed jobs, assignments and recent activity. Empty state if no
    data; never invent.
3.  **RFQ list:** table with RFQ ref, customer, process, received/due
    dates, owner, lifecycle, processing status, parts count and updated
    time; filters/search/sort/pagination.
4.  **Create RFQ:** customer, customer RFQ ref, received/due date,
    process, priority, owner, notes; save draft.
5.  **RFQ detail workspace:** Overview, Documents, Extracted Data, Gaps,
    Conflicts, Cost & Special Requirements, Drawing Revisions, Similar
    Quotes, Activity/Audit. Header shows RFQ, customer, due date,
    process, owner, separate lifecycle and processing status. Actions:
    upload, retry where allowed, export, mark Ready only when backend
    permits.
6.  **Upload/processing:** drag-drop and browse, multiple files,
    supported formats/limits, progress, cancel/retry if API supports,
    uploader/time/status, warnings, preview/download via authorised
    endpoints.
7.  **F1 extraction review:** part-wise table for part number,
    description, revision, quantity, material, thickness, finish,
    tolerance, delivery and review state. Expand field to show candidate
    value, confidence, exact excerpt, source
    file/page/sheet/cell/region. Clicking evidence opens viewer at
    correct page/region. Show multiple candidates. Confirm/edit/reject
    with reason. Distinguish not-found, unreadable, low-confidence,
    unconfirmed, confirmed, edited, rejected.
8.  **F2 gaps:** group by RFQ/part/checklist;
    required/conditional/optional and explanation; mark not applicable
    with reason; resolve/reopen; editable clarification email draft;
    copy/download only, no send.
9.  **F3 conflicts:** side-by-side values and sources, severity/status,
    normalisation explanation; click source; resolve with chosen value
    and reason; blocking banner for unresolved critical conflicts. Never
    override backend readiness.
10. **F5 flags:** group by category/severity (tolerance, certificate,
    inspection, coating, packing, quantity breaks, outside processing,
    standards, delivery); source excerpt; confirm/dismiss/add caveat;
    show no price is calculated.
11. **F4 revision comparison:** select two revisions; progress and
    alignment warnings; split/overlay PDF view; added/removed/modified
    text and visual regions; annotated report; affected fields/flags
    re-review; low-quality scans show manual review required.
12. **F6 history:** import XLSX/CSV/supported PDF with mapping preview,
    row errors and confirmation; ranked matches show original
    reference/date/quantity/recorded price/currency and match reasons.
    Warn old price is historical, not a recommendation. No use-price
    action.
13. **Checklists & Rules:** process templates with
    required/conditional/optional; cost-driver rules, patterns,
    categories, severity, caveat templates; validate expressions/regex
    and audit changes.
14. **Customers:** CRUD/search/detail and associated RFQs.
15. **Audit:** chronological actor/time/action/target/old-new/reason;
    read-only, no edit/delete.
16. **Exports:** Excel/PDF selection, contents and unresolved warning,
    job progress, authorised download; output is persisted backend
    state.
17. **Users/settings:** role-aware user management and organisation
    settings exposed by API.

## Interaction rules

Every button works and gives success/error feedback. Confirm destructive
actions. Prevent duplicate submissions. Preserve drafts and warn on
unsaved navigation. Put filters/sort/page in URL. Use loading, empty,
partial failure, processing, success and error states. Handle large
tables with pagination/virtualisation. Keyboard and screen-reader
accessible.

## API integration

Inspect OpenAPI; align TypeScript types to actual backend schemas
(generate types if practical). One typed API client with environment
base URL, central auth/error handling/cancellation. Use TanStack Query
hooks and mutation invalidation. Handle 401/403/404/409/422/5xx
distinctly. A 409 asks user to refresh/review; never silently overwrite.
Backend readiness is authoritative. No scattered fetch calls and no
hard-coded results.

## Suggested structure

`app/` providers/routes/shell; `components/layout`; `components/data`;
`components/documents`; `components/review`; `features/auth`,
`dashboard`, `rfqs`, `customers`, `checklists`, `quote-history`,
`settings`; `lib/api`, `lib/query`, `lib/format`, `lib/permissions`,
`lib/validation`; `types`. Adapt to repo.

## Tests and deliverables

TypeScript strict mode; tests for validation, key components and flows
(create RFQ, upload, extraction review, gap action, conflict resolution,
Ready gating, revision compare, quote import/matches, export);
accessibility and responsive checks; lint/typecheck/build. Include
`.env.example` and README. Demo mode must be visibly labelled and
isolated.

## Acceptance flow

A user signs in, creates RFQ, uploads email/PDF/XLSX, sees processing,
reviews source-linked extraction, confirms/edits/rejects, sees missing
requirements and edits clarification draft, resolves conflicts and sees
Ready blocked until critical issues resolve, reviews cost flags,
compares drawing revisions, imports history and sees explained matches,
inspects audit, exports Excel/PDF and cannot access another
organisation's data.

Start by inspecting the repo and mapping the workflow. Then implement
the full frontend against the real backend. Do not stop at a visual
shell.
