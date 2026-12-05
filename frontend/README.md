# RFQ Intelligence Desk — Frontend

React, TypeScript, Vite, Tailwind CSS, React Router, TanStack Query, React Hook Form, and Zod UI for the review-first RFQ workflow.

## Local setup

Requirements: Node.js 20.19+ or 22.12+.

```powershell
cd frontend
npm ci
Copy-Item .env.example .env
npm run dev
```

The frontend defaults to `/api/v1`, with Vite proxying `/api` to `http://127.0.0.1:8000`. Start the FastAPI service from `backend/` as described in the repository [README](../README.md). Set `VITE_API_BASE_URL` only when using a different API origin/path.

Self-service account creation is available from the Sign in page. Google sign-in/sign-up is optional and appears when `VITE_GOOGLE_CLIENT_ID` is set; configure the matching `GOOGLE_CLIENT_ID` for the backend as described in the repository README.

```powershell
npm test -- --run
npm run build
npm run preview
```

## Application areas

- Workspace dashboard, RFQ search/filter/pagination, RFQ creation and review
- Source documents, evidence-backed extraction, gaps, conflicts, flags, and readiness
- Customer records and historical quote search/import
- Checklist and cost-driver configuration
- Drawing revision comparison, similar historical quotes, PDF/Excel exports
- Notifications, read-only audit trail, organisation, invitations, and roles

## Integration and safety

The frontend uses the backend `/api/v1` contract. Lists support the service's paginated `{ items, total, page, page_size }` shape; errors are displayed rather than replaced with mock responses. File downloads and previews use authenticated requests. Tenant scope and role authorization are determined by the backend, not browser-supplied organisation identifiers.

Review decisions require a reason where applicable. Readiness is service-authoritative and cannot be overridden in the UI. Historical quotes are labelled as references and cannot populate a new quote.

Available document formats are PDF, XLSX, CSV, EML, and common images. MSG parsing, OCR, and EML attachment extraction are unavailable. Scanned/unreadable content is flagged for manual review; users are not shown success-shaped extraction results for unsupported content.
