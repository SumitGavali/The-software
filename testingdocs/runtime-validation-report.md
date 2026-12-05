# Runtime Validation Report

**Generated**: 2026-12-04
**Target**: `D:\Projects\THE SOFTWARE`
**Fixture**: `testingdocs\00_README_Test_Instructions.txt` and the supplied synthetic RFQ package

## Summary

| Step | Status | Exit code | Details |
|---|---|---:|---|
| Backend startup | PASS | 0 | Uvicorn started against the migrated workspace SQLite database; `/api/v1/health` returned HTTP 200 |
| Backend tests | PASS | 0 | 34 tests passed, including supplied-package acceptance and regression tests |
| Frontend tests | PASS | 0 | 2 test files; 9 tests passed |
| Frontend production build | PASS | 0 | TypeScript check and Vite build succeeded; Vite reported a bundle-size advisory (>500 kB) |
| Alembic migration check | PASS | 0 | Upgraded the configured database from `e7b80a5c1f62` to `f2a91c6d4e08`; `alembic check` found no model/migration drift |
| Browser smoke | PASS | 0 | Signed up, created a customer, saved an RFQ with due date and owner blank, then verified the saved values |

**Overall**: PASS for the supplied acceptance criteria. The browser check covered the RFQ creation path; package intake/review paths were exercised by backend integration tests.

## Follow-up runtime error

The later screenshot/log showed `GET /readiness` failing because SQLite lacked `source_documents.parent_document_id` and `attachment_report`. The application database was still at `e7b80a5c1f62`, while the current model requires migration `f2a91c6d4e08`. With approval, that additive migration was applied to the configured workspace database. Both columns are now present, the database is at `f2a91c6d4e08 (head)`, `alembic check` passes, and the API starts with `/api/v1/health` returning HTTP 200.

## Acceptance results

| Acceptance check | Result | Evidence |
|---|---|---|
| BRK-204 material | PASS | `AISI 304` extracted with schedule-cell evidence and left `unconfirmed` |
| BRK-204 quantity | PASS | `5000` extracted with schedule evidence; the email's `500` and schedule's `5000` are both preserved in the quantity conflict |
| CLP-118 material and finish | PASS | `CRCA IS 513` and `Zinc plating` extracted with schedule evidence and left unconfirmed |
| Missing vs. found-unconfirmed | PASS | Candidate-backed material/thickness/finish/part/quantity are not represented as missing; the absent coating acceptance range remains a missing item and can be clarified |
| Revision comparison | PASS | Rev A → Rev B identifies the tolerance change and the new Rev B masking requirement with evidence |
| Revision context/current designation | PASS | Superseded Rev A is not treated as an active conflict; current-drawing designation is explicit and audited |
| Coating flag deduplication | PASS | One logical coating flag per relevant part/rule, with evidence from applicable sources aggregated |
| Historical quote lookup | PASS | Historical records and recorded prices remain reference-only and are not auto-applied |
| Audit and export | PASS | Review decisions generate audit events; export reflects persisted decisions |
| EML attachments | PASS | Supported PDF attachments are extracted as child sources; unsupported/corrupt attachments are reported and require attention rather than silently completing |
| Optional RFQ fields | PASS | Browser smoke created an RFQ with blank due date and unassigned owner; saved details show `—` for both |

## Environment and verdict

```yaml
environment:
  docker: UNAVAILABLE — docker info reported the daemon was not responding
  node: AVAILABLE — v22.16.0
  playwright: AVAILABLE — Chromium installation command completed; browser smoke executed in the integrated browser
  infra-tier: FALLBACK(embedded/in-memory) — Docker daemon unavailable; backend integration tests and startup used isolated SQLite
  browser-tier: PRIMARY(Playwright) — real browser exercised signup, customer creation, and blank-optional-field RFQ creation
startup: PASS — uvicorn on the migrated workspace SQLite database; /api/v1/health returned 200
integration: PASS — exit_code: 0, passed: 34, failed: 0, skipped: 0; backend unit, API, and supplied-package acceptance coverage
e2e: PASS — exit_code: 0, signup/customer/RFQ creation and persisted blank optional fields verified in the browser
overall: PASS — all supplied acceptance checks pass; production database fidelity is not covered because Docker was unavailable
```

The SQLite fallback reduces production-database fidelity; no production database was configured. The browser smoke did not repeat the full six-document package upload because that intake and review behavior is covered by the backend acceptance tests.

## Test assets

- `backend\tests\acceptance\test_intake_and_gaps.py`
- `backend\tests\acceptance\test_revision_and_flags.py`
- `backend\tests\acceptance\test_history_audit_export.py`
- `backend\tests\acceptance\test_eml_attachments.py`
- `backend\tests\test_rfq_optional_fields.py`
- `backend\tests\test_pipeline_extraction.py`
