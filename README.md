# RFQ Intelligence Desk

A review-first RFQ workspace with a React/TypeScript frontend and a FastAPI backend. Extracted values remain unconfirmed until a reviewer acts; readiness, exports, tenant scope, and access control are enforced by the service.

## Requirements

- Python 3.11+
- Node.js 20.19+ or 22.12+

## Run locally (Windows PowerShell)

### Backend

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set a local secret in `backend\.env` (do not use the development default outside local development), then apply migrations and start the API:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

When updating an existing workspace, apply migrations to the same database configured for the API before using the updated application.

The API is served at `http://127.0.0.1:8000`; OpenAPI documentation is at `http://127.0.0.1:8000/docs`. SQLite and local file storage are the development defaults. Set `DATABASE_URL` to a PostgreSQL connection string for PostgreSQL.

Open the frontend and choose **Create an organisation account** for password sign-up. The first account becomes that organisation's administrator; users can also be added by invitation from User Settings. Google sign-in/sign-up is optional: create a Google OAuth 2.0 web client, add your frontend origin (for local development, `http://localhost:5173`) to its authorized JavaScript origins, and set the same client ID in `backend\.env` as `GOOGLE_CLIENT_ID` and `frontend\.env` as `VITE_GOOGLE_CLIENT_ID`. Google sign-up asks for an organisation name and creates its first administrator. Do not put Google client secrets in frontend configuration.

Optionally create clearly labelled synthetic demo data:

```powershell
$env:DEMO_ADMIN_EMAIL = "admin@example.com"
$env:DEMO_ADMIN_PASSWORD = "use-a-unique-local-password"
.\.venv\Scripts\python.exe .\scripts\seed_demo.py
```

### Frontend

In another terminal:

```powershell
cd frontend
npm ci
Copy-Item .env.example .env
npm run dev
```

Open the Vite URL (normally `http://localhost:5173`). Local Vite requests use `/api/v1` through the development proxy. Production builds default to the Render API at `https://the-software.onrender.com/api/v1`; set `VITE_API_BASE_URL` in the hosting provider to override it.

## Verification

```powershell
# From backend
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m alembic check

# From frontend
npm test -- --run
npm run build
```

## Implemented boundaries

- Part-level findings are associated by explicit part/drawing identifiers; ambiguous legacy associations require review after migration. XLSX evidence retains worksheet and cell locations, and candidate values remain unconfirmed until reviewed.
- Material equivalence is never inferred. An organisation may explicitly configure approved aliases in its settings, for example `{"aliases":{"materials":{"SS304":"AISI 304"}}}`.
- PDF and Excel handoff exports group findings by part and include candidate review state, evidence, conflicts, gaps, cost-driver findings, revision comparisons, and reviewer history.
- PDF, XLSX, CSV, EML, and common image uploads are supported. Supported EML attachments are extracted as child sources; unsupported or failed attachments are reported and require attention. MSG parsing and OCR are not implemented.
- Scanned or unreadable documents are marked for manual review; the service does not silently treat unsupported extraction as success.
- PDF quote-history import accepts labelled `Field: value` / `Field = value` text entries and rejects unsupported layouts instead of mapping arbitrary PDF lines.
- Historical quote matches are reference-only. Pricing is never copied into new quotes or automatically approved.
- Revision comparisons combine text and raster differences. Page alignment, scan quality, and detected changes require human verification.
- Local processing uses a two-worker in-process queue; run one API process for this development queue. Production multi-worker deployments require an external durable job broker.
- The default SQLite database and storage directory are for development. Configure backups, secret management, PostgreSQL, private object storage, and a durable queue before production use.

## Render deployment

The root `render.yaml` defines a React static site, a FastAPI service, and a managed PostgreSQL database. Connect the GitHub repository to Render and create a Blueprint from that file. The API applies Alembic migrations during its paid pre-deploy step; set the Google OAuth client ID only if Google sign-in is enabled.

The initial configuration uses one API instance with a persistent disk for uploaded files. This is a practical pilot setup, not a scale-out or disaster-recovery strategy: the processing queue is in-process, and the disk is not replicated object storage. Before selling to customers, configure and test database backups, move uploads to private object storage, and replace the in-process queue with a durable worker/broker. Choose paid Render plans appropriate to your workload; do not use expiring/free database tiers for customer data. If you add a custom frontend domain, update `CORS_ORIGINS` on the API and the OAuth authorized origins.
