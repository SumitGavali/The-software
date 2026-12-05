import csv
import io
import time
from email.message import EmailMessage

import pymupdf
from openpyxl import Workbook, load_workbook

from app.models import (
    CostDriverFlag,
    CostDriverFlagEvidence,
    ConflictFinding,
    Part,
    PartRevision,
    ProcessingJob,
    ReviewDecision,
    RevisionSupersession,
)
from app.services.defaults import install_defaults


def _pdf(text: str) -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((60, 70), "SYNTHETIC TEST RFQ")
    page.insert_text((60, 110), text, fontsize=11)
    content = document.tobytes()
    document.close()
    return content


def _xlsx(rows: list[list[str]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Parts"
    for row in rows:
        sheet.append(row)
    content = io.BytesIO()
    workbook.save(content)
    return content.getvalue()


def _eml(body: str) -> bytes:
    message = EmailMessage()
    message["Subject"] = "RFQ quantity and engineering clarification"
    message["From"] = "customer@example.com"
    message.set_content(body)
    return message.as_bytes()


def _wait_for_jobs(context, rfq_id: str, expected: int = 2):
    client = context["client"]
    headers = context["headers"]
    for _ in range(100):
        response = client.get("/api/v1/processing/jobs", headers=headers)
        jobs = [job for job in response.json()["items"] if job["rfq_id"] == rfq_id]
        if len(jobs) >= expected and all(job["status"] in {"completed", "failed"} for job in jobs):
            return jobs
        time.sleep(0.05)
    raise AssertionError("Document processing did not finish in time.")


def test_upload_review_conflict_quote_revision_and_export_flow(test_context):
    client = test_context["client"]
    headers = test_context["headers"]
    db = test_context["factory"]()
    install_defaults(db, test_context["organisation"].id)
    db.commit()
    db.close()

    created = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={
            "customer_id": test_context["customer"].id,
            "customer_rfq_reference": "SYN-100",
            "received_date": "2026-12-01",
            "due_date": "2026-12-30",
            "process": "sheet_metal",
            "priority": "high",
        },
    )
    assert created.status_code == 201, created.text
    rfq_id = created.json()["id"]

    pdf1 = _pdf(
        "Part Number: ENC-100\nRevision: A\nQuantity: 25\nMaterial: SS304\n"
        "Finish: Powder coat black\nDelivery: 2026-12-20\n"
        "Certificate: Material certificate required\nInspection: FAI required"
    )
    pdf2 = _pdf(
        "Part Number: ENC-100\nRevision: B\nQuantity: 50\nMaterial: AISI 304\n"
        "Finish: Powder coat black\nDelivery: 2026-12-20\n"
        "Certificate: Material certificate required"
    )
    for name, content in [("revision-a.pdf", pdf1), ("revision-b.pdf", pdf2)]:
        uploaded = client.post(
            f"/api/v1/rfqs/{rfq_id}/documents",
            headers=headers,
            files={"files": (name, content, "application/pdf")},
        )
        assert uploaded.status_code == 201, uploaded.text
    jobs = _wait_for_jobs(test_context, rfq_id)
    assert all(job["status"] == "completed" for job in jobs)

    fields_response = client.get(f"/api/v1/rfqs/{rfq_id}/extractions", headers=headers)
    assert fields_response.status_code == 200
    fields = fields_response.json()["items"]
    assert any(item["field_name"] == "part_number" and item["evidence"]["page"] == 1 for item in fields)
    assert all(item["status"] == "unconfirmed" for item in fields)
    assert any(item["field_name"] == "quantity" for item in fields)

    conflicts = client.get(f"/api/v1/rfqs/{rfq_id}/conflicts", headers=headers).json()["items"]
    assert any(item["field_name"] == "quantity" and item["severity"] == "critical" for item in conflicts)
    gaps = client.get(f"/api/v1/rfqs/{rfq_id}/gaps", headers=headers).json()["items"]
    assert any("thickness" in item["name"].lower() for item in gaps)

    for item in fields:
        if item["field_name"] in {"part_number", "quantity", "material", "finish", "delivery"}:
            response = client.post(
                f"/api/v1/review/fields/{item['id']}/decision",
                headers=headers,
                json={"action": "confirm"},
            )
            assert response.status_code == 200, response.text
    for item in gaps:
        resolved = client.post(
            f"/api/v1/review/gaps/{item['id']}/decision",
            headers=headers,
            json={"action": "resolve", "value": "1.5 mm", "reason": "Estimator confirmed requirement with customer."},
        )
        assert resolved.status_code == 200, resolved.text
    thickness = next(item for item in gaps if "thickness" in item["name"].lower())
    reviewed_gap = client.get(f"/api/v1/rfqs/{rfq_id}/gaps", headers=headers).json()["items"]
    assert next(item for item in reviewed_gap if item["id"] == thickness["id"])["resolved_value"] == "1.5 mm"
    for item in conflicts:
        if item["severity"] == "critical":
            chosen = item["candidates"][0]["value"]
            resolved = client.post(
                f"/api/v1/review/conflicts/{item['id']}/decision",
                headers=headers,
                json={"action": "resolve", "chosen_value": chosen, "reason": "Customer confirmed the revised quantity."},
            )
            assert resolved.status_code == 200, resolved.text
    flags = client.get(f"/api/v1/rfqs/{rfq_id}/flags", headers=headers).json()["items"]
    assert flags
    for item in flags:
        action = "confirm" if item["category"] == "inspection" else "dismiss"
        body = {"action": action}
        if action == "dismiss":
            body["reason"] = "Reviewed and not applicable to this order."
        response = client.post(
            f"/api/v1/review/flags/{item['id']}/decision",
            headers=headers,
            json=body,
        )
        assert response.status_code == 200, response.text

    readiness = client.get(f"/api/v1/rfqs/{rfq_id}/readiness", headers=headers).json()
    assert readiness["is_ready"] is True, readiness
    assert client.post(f"/api/v1/rfqs/{rfq_id}/ready", headers=headers).status_code == 200

    quote_csv = io.StringIO()
    writer = csv.DictWriter(
        quote_csv,
        fieldnames=["quote_reference", "part_number", "description", "material", "process", "quantity", "recorded_price", "currency"],
    )
    writer.writeheader()
    writer.writerow({
        "quote_reference": "HIST-1", "part_number": "ENC-100", "description": "Sheet metal enclosure",
        "material": "SS304", "process": "sheet_metal", "quantity": "25", "recorded_price": "125.00", "currency": "USD",
    })
    quote_csv.seek(0)
    preview = client.post(
        "/api/v1/quote-history/imports/preview",
        headers=headers,
        files={"file": ("quotes.csv", quote_csv.getvalue().encode(), "text/csv")},
    )
    assert preview.status_code == 200, preview.text
    mapping = preview.json()["mappings"]
    imported = client.post(
        f"/api/v1/quote-history/imports/{preview.json()['id']}/confirm",
        headers=headers,
        json={"mappings": mapping},
    )
    assert imported.status_code == 200, imported.text
    matches = client.get(f"/api/v1/rfqs/{rfq_id}/similar-quotes", headers=headers).json()["items"]
    assert matches and matches[0]["part_number"] == "ENC-100"
    assert matches[0]["historical_only"] is True

    revision = client.post(
        f"/api/v1/rfqs/{rfq_id}/revision-comparisons",
        headers=headers,
        json={"from_revision_id": jobs[0]["document_id"], "to_revision_id": jobs[1]["document_id"]},
    )
    assert revision.status_code == 201, revision.text
    assert revision.json()["changes"]
    report_path = revision.json()["report_url"]
    report = client.get(report_path, headers=headers)
    assert report.status_code == 200
    assert report.headers["content-type"] == "application/pdf"
    assert len(report.content) > 100

    export = client.post(
        "/api/v1/exports",
        headers=headers,
        json={"format": "xlsx", "rfq_ids": [rfq_id], "include_unresolved": True},
    )
    assert export.status_code == 202, export.text
    export_id = export.json()["id"]
    for _ in range(100):
        job = client.get(f"/api/v1/exports/{export_id}", headers=headers).json()
        if job["status"] in {"completed", "failed"}:
            break
        time.sleep(0.05)
    assert job["status"] == "completed", job
    downloaded = client.get(f"/api/v1/exports/{export_id}/download", headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"PK")


def test_labelled_pdf_quote_history_preview(test_context):
    pdf = _pdf(
        "Quote reference: HIST-PDF-1\nQuote date: 2026-10-12\n"
        "Part number: PART-42\nDescription: Machined bracket\n"
        "Quantity: 12\nPrice: 75.50\nCurrency: USD"
    )
    response = test_context["client"].post(
        "/api/v1/quote-history/imports/preview",
        headers=test_context["headers"],
        files={"file": ("quote-history.pdf", pdf, "application/pdf")},
    )

    assert response.status_code == 200, response.text
    preview = response.json()
    assert not preview["errors"]
    assert preview["rows"][0]["part_number"] == "PART-42"
    assert preview["rows"][0]["recorded_price"] == "75.50"


def test_readiness_blocks_unreviewed_required_fields_and_critical_conflicts(test_context):
    client = test_context["client"]
    headers = test_context["headers"]
    created = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={
            "customer_id": test_context["customer"].id,
            "customer_rfq_reference": "BLOCK-1",
            "received_date": "2026-12-01",
            "process": "sheet_metal",
        },
    )
    result = client.get(f"/api/v1/rfqs/{created.json()['id']}/readiness", headers=headers)
    assert result.status_code == 200
    assert result.json()["is_ready"] is False
    assert any("No source documents" in blocker for blocker in result.json()["blockers"])
    assert client.post(f"/api/v1/rfqs/{created.json()['id']}/ready", headers=headers).status_code == 409


def test_part_scoped_real_fixture_regressions_and_exports(test_context):
    client = test_context["client"]
    headers = test_context["headers"]
    db = test_context["factory"]()
    install_defaults(db, test_context["organisation"].id)
    db.commit()
    db.close()

    created = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={
            "customer_id": test_context["customer"].id,
            "customer_rfq_reference": "QA-MULTIPART-1",
            "received_date": "2026-12-01",
            "process": "sheet_metal",
        },
    )
    assert created.status_code == 201, created.text
    rfq_id = created.json()["id"]

    spreadsheet = _xlsx([
        ["Manufacturing RFQ - part schedule"],
        ["Part Number", "Drawing Number", "Description", "Revision", "Quantity", "Material", "Thickness", "Finish"],
        ["BRK-204", "NSI-BRK-204", "Mounting Bracket, sensor support", "B", "5000", "AISI 304", "1.5 mm", "Powder coat RAL 7035"],
        ["CLP-118", "NSI-CLP-118", "Cable retaining clip", "A", "1200", "CRCA IS 513", "1.2 mm", "Zinc plating"],
    ])
    clarification = _eml(
        "Part Number: BRK-204\n"
        "Quantity: 500\n"
        "Delivery: 4 weeks from PO\n"
        "Drawing Revision: B\n"
        "Drawing Revision A is superseded by Drawing Revision B.\n"
        "Inspection: FAI required"
    )
    drawing_a = _pdf(
        "Part Number: BRK-204\nDrawing Number: NSI-BRK-204\n"
        "Description: Mounting Bracket, sensor support\nDrawing Revision: A\n"
        "Material: AISI 304\nThickness: 1.5 mm\nFinish: Powder coat RAL 7035\n"
        "Slot position: 10 mm\nTolerance: +/- 0.1 mm"
    )
    drawing_b = _pdf(
        "Part Number: BRK-204\nDrawing Number: NSI-BRK-204\n"
        "Description: Mounting Bracket, sensor support\nDrawing Revision: B\n"
        "Specification Revision: 02\nMaterial: SS304\nThickness: 1.5 mm\n"
        "Finish: Powder coat RAL 7035\nSlot position: 12 mm\nTolerance: +/- 0.2 mm\n"
        "Inspection: FAI required"
    )
    clip_drawing = _pdf(
        "Part Number: CLP-118\nDrawing Number: NSI-CLP-118\n"
        "Description: Cable retaining clip\nDrawing Revision: A\n"
        "Material: CRCA IS 513\nThickness: 1.2 mm\nFinish: Zinc plating"
    )
    files = [
        ("parts.xlsx", spreadsheet, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("clarification.eml", clarification, "message/rfc822"),
        ("brk-revision-a.pdf", drawing_a, "application/pdf"),
        ("brk-revision-b.pdf", drawing_b, "application/pdf"),
        ("clip-drawing.pdf", clip_drawing, "application/pdf"),
    ]
    for filename, content, media_type in files:
        uploaded = client.post(
            f"/api/v1/rfqs/{rfq_id}/documents",
            headers=headers,
            files={"files": (filename, content, media_type)},
        )
        assert uploaded.status_code == 201, uploaded.text
    jobs = _wait_for_jobs(test_context, rfq_id, expected=len(files))
    assert all(job["status"] == "completed" for job in jobs), jobs
    assert client.get(f"/api/v1/rfqs/{rfq_id}", headers=headers).json()["processing_status"] == "completed"

    fields = client.get(f"/api/v1/rfqs/{rfq_id}/extractions", headers=headers).json()["items"]
    assert {"BRK-204", "CLP-118"} <= {item["part_number"] for item in fields}
    db = test_context["factory"]()
    part_by_name = {part.part_number: part for part in db.query(Part).filter(Part.rfq_id == rfq_id).all()}
    db.close()
    assert set(part_by_name) == {"BRK-204", "CLP-118"}
    assert any(
        item["field_name"] == "description"
        and item["part_number"] == "BRK-204"
        and item["value"] == "Mounting Bracket, sensor support"
        for item in fields
    )
    assert any(
        item["field_name"] == "thickness" and item["part_number"] == "CLP-118"
        and item["value"] == "1.2 mm" and item["association_status"] == "matched"
        for item in fields
    )
    assert any(
        item["field_name"] == "thickness" and item["part_number"] == "BRK-204"
        and item["value"] == "1.5 mm"
        for item in fields
    )

    conflicts = client.get(f"/api/v1/rfqs/{rfq_id}/conflicts", headers=headers).json()["items"]
    active_conflicts = [item for item in conflicts if item["status"] in {"open", "needs_review"}]
    assert any(
        item["field_name"] == "quantity" and item["part_number"] == "BRK-204"
        and {candidate["value"] for candidate in item["candidates"]} >= {"500", "5000"}
        for item in active_conflicts
    )
    assert any(item["field_name"] == "material" and item["part_number"] == "BRK-204" for item in active_conflicts)
    assert all(
        len({candidate.get("part_id") for candidate in item["candidates"]}) <= 1
        for item in active_conflicts
    )
    assert not any(
        item["field_name"] == "material" and item["part_number"] == "CLP-118"
        for item in active_conflicts
    )
    assert not any(
        item["field_name"] == "revision"
        and {candidate.get("revision_namespace") for candidate in item["candidates"]}
        >= {"drawing", "specification"}
        for item in active_conflicts
    )

    gaps = client.get(f"/api/v1/rfqs/{rfq_id}/gaps", headers=headers).json()["items"]
    assert not any(item["name"].lower().find("thickness") >= 0 and item["status"] == "open" for item in gaps)
    assert not any(item["name"].lower().find("delivery") >= 0 and item["status"] == "open" for item in gaps)
    assert any(item["name"].lower().find("delivery") >= 0 and item["status"] == "found_unconfirmed" for item in gaps)
    assert any(item["name"].lower().find("thickness") >= 0 and item["part_number"] == "CLP-118"
               and item["status"] == "found_unconfirmed" for item in gaps)

    db = test_context["factory"]()
    supersession = db.query(RevisionSupersession).filter(RevisionSupersession.rfq_id == rfq_id).one()
    assert (supersession.from_revision, supersession.to_revision) == ("A", "B")
    superseded_revision = db.query(PartRevision).filter(
        PartRevision.part_id == part_by_name["BRK-204"].id,
        PartRevision.revision_label == "A",
    ).one()
    assert superseded_revision.status == "superseded"
    brk_part_id = part_by_name["BRK-204"].id
    coating_rule = db.query(CostDriverFlag).filter(
        CostDriverFlag.rfq_id == rfq_id,
        CostDriverFlag.part_id == brk_part_id,
        CostDriverFlag.name == "Special coating or plating",
        CostDriverFlag.revision_namespace == "drawing",
        CostDriverFlag.revision_label == "B",
    ).one()
    coating_evidence = db.query(CostDriverFlagEvidence).filter(
        CostDriverFlagEvidence.flag_id == coating_rule.id,
    ).all()
    assert len(coating_evidence) >= 2
    inspection_rule = db.query(CostDriverFlag).filter(
        CostDriverFlag.rfq_id == rfq_id,
        CostDriverFlag.part_id == brk_part_id,
        CostDriverFlag.name == "Inspection or FAI",
        CostDriverFlag.revision_namespace == "drawing",
        CostDriverFlag.revision_label == "B",
    ).one()
    assert len(db.query(CostDriverFlagEvidence).filter(
        CostDriverFlagEvidence.flag_id == inspection_rule.id,
    ).all()) >= 2
    coating_flag_id, inspection_flag_id = coating_rule.id, inspection_rule.id
    db.close()
    dismissed = client.post(
        f"/api/v1/review/flags/{coating_flag_id}/decision",
        headers=headers,
        json={"action": "dismiss", "reason": "Confirmed as customer-approved finish."},
    )
    confirmed = client.post(
        f"/api/v1/review/flags/{inspection_flag_id}/decision",
        headers=headers,
        json={"action": "confirm"},
    )
    assert dismissed.status_code == 200 and confirmed.status_code == 200

    alias_response = client.patch(
        "/api/v1/organisations/current",
        headers=headers,
        json={"settings": {"aliases": {"materials": {"SS304": "AISI 304"}}}},
    )
    assert alias_response.status_code == 200, alias_response.text
    db = test_context["factory"]()
    assert any(
        conflict.field_name == "material" and conflict.part_id == brk_part_id
        and conflict.status == "not_applicable"
        for conflict in db.query(ConflictFinding).filter(ConflictFinding.rfq_id == rfq_id).all()
    )
    db.close()

    readiness = client.get(f"/api/v1/rfqs/{rfq_id}/readiness", headers=headers).json()
    assert readiness["is_ready"] is False
    assert any("critical conflict" in blocker for blocker in readiness["blockers"])

    documents = client.get(f"/api/v1/rfqs/{rfq_id}/documents", headers=headers).json()["items"]
    drawing_a_doc = next(item for item in documents if item["filename"] == "brk-revision-a.pdf")
    drawing_b_doc = next(item for item in documents if item["filename"] == "brk-revision-b.pdf")
    comparison = client.post(
        f"/api/v1/rfqs/{rfq_id}/revision-comparisons",
        headers=headers,
        json={"from_revision_id": drawing_a_doc["id"], "to_revision_id": drawing_b_doc["id"]},
    )
    assert comparison.status_code == 201, comparison.text
    compared = comparison.json()
    assert compared["from_document"]["revision"] == "A"
    assert compared["to_document"]["revision"] == "B"
    assert any("slot_position" in change["affected_fields"] for change in compared["changes"])
    assert any("tolerance" in change["affected_fields"] for change in compared["changes"])
    assert "No dimensional or manufacturing interpretation" in compared["warning"]
    fields_after_comparison = client.get(
        f"/api/v1/rfqs/{rfq_id}/extractions", headers=headers
    ).json()["items"]
    assert any(
        item["part_number"] == "BRK-204" and item["field_name"] == "slot_position"
        and item["status"] == "needs_review"
        for item in fields_after_comparison
    )
    reviewed_flags = client.get(f"/api/v1/rfqs/{rfq_id}/flags", headers=headers).json()["items"]
    assert next(item for item in reviewed_flags if item["id"] == coating_flag_id)["status"] == "dismissed"
    assert next(item for item in reviewed_flags if item["id"] == inspection_flag_id)["status"] == "needs_review"
    db = test_context["factory"]()
    decision_actions = {
        item.action for item in db.query(ReviewDecision).filter(ReviewDecision.rfq_id == rfq_id).all()
    }
    db.close()
    assert {"dismiss", "confirm"} <= decision_actions

    def export_file(file_format):
        response = client.post(
            "/api/v1/exports",
            headers=headers,
            json={"format": file_format, "rfq_ids": [rfq_id], "include_unresolved": True},
        )
        assert response.status_code == 202, response.text
        export_id = response.json()["id"]
        for _ in range(120):
            job = client.get(f"/api/v1/exports/{export_id}", headers=headers).json()
            if job["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        assert job["status"] == "completed", job
        download = client.get(f"/api/v1/exports/{export_id}/download", headers=headers)
        assert download.status_code == 200
        return download.content

    workbook = load_workbook(io.BytesIO(export_file("xlsx")), data_only=True)
    part_rows = list(workbook["Parts and Fields"].iter_rows(values_only=True))
    assert any(row[1] == "BRK-204" and row[4] == "quantity" and row[6] == "unconfirmed" for row in part_rows)
    assert any(row[1] == "CLP-118" and row[4] == "thickness" and row[5] == "1.2 mm" for row in part_rows)
    findings_rows = list(workbook["Review Findings"].iter_rows(values_only=True))
    assert any(row[3] == "Conflict" and row[4] == "quantity" and row[6] == "open" for row in findings_rows)
    assert any(row[0] == "QA-MULTIPART-1" for row in workbook["Revision Comparisons"].iter_rows(values_only=True))

    pdf_bytes = export_file("pdf")
    pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    pdf_text = "\n".join(page.get_text() for page in pdf_doc)
    pdf_doc.close()
    assert "BRK-204" in pdf_text and "CLP-118" in pdf_text
    assert "found_unconfirmed" in pdf_text
    assert "Quantity" in pdf_text and "5000" in pdf_text and "500" in pdf_text
