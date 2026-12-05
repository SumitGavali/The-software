from email.message import EmailMessage
import re
import time


def test_supplied_package_candidates_have_evidence_and_distinguish_gaps(provided_rfq):
    context = provided_rfq["context"]
    client = context["client"]
    headers = context["headers"]
    rfq_id = provided_rfq["rfq_id"]

    assert client.get(f"/api/v1/rfqs/{rfq_id}/extractions").status_code == 401
    fields = client.get(f"/api/v1/rfqs/{rfq_id}/extractions", headers=headers).json()["items"]

    def candidate(part, name, value):
        return next(
            (
                item for item in fields
                if item["part_number"] == part
                and item["field_name"] == name
                and item["value"] == value
            ),
            None,
        )

    failures = []
    expected = [
        ("BRK-204", "material", "AISI 304", "02_Customer_Part_Schedule.xlsx"),
        ("BRK-204", "quantity", "5000", "02_Customer_Part_Schedule.xlsx"),
        ("CLP-118", "material", "CRCA IS 513", "02_Customer_Part_Schedule.xlsx"),
        ("CLP-118", "finish", "Zinc plating", "02_Customer_Part_Schedule.xlsx"),
    ]
    for part, field_name, value, source_name in expected:
        item = candidate(part, field_name, value)
        if not item:
            failures.append(f"Missing candidate: {part} {field_name}={value}")
            continue
        if item["status"] != "unconfirmed":
            failures.append(f"{part} {field_name} should remain unconfirmed, got {item['status']}")
        if not item["evidence"] or item["evidence"]["document_name"] != source_name:
            failures.append(f"{part} {field_name} lacks schedule evidence")
        if field_name in {"material", "quantity"} and not item["evidence"].get("cell"):
            failures.append(f"{part} {field_name} has no spreadsheet cell location")

    gaps = client.get(f"/api/v1/rfqs/{rfq_id}/gaps", headers=headers).json()["items"]
    candidate_backed_names = {
        "material and grade",
        "thickness",
        "finish",
        "part number",
        "quantity",
    }
    false_missing = [
        item["name"] for item in gaps
        if item["status"] == "missing" and item["name"].casefold() in candidate_backed_names
    ]
    if false_missing:
        failures.append(
            "Candidate-backed fields are still shown as missing: "
            + ", ".join(sorted(set(false_missing)))
        )
    clarification = client.get(
        f"/api/v1/rfqs/{rfq_id}/clarification-draft",
        headers=headers,
    ).json()["body"].casefold()
    false_questions = [
        name for name in ("material and grade", "thickness", "finish", "part number")
        if re.search(rf"(?m)^-\s*{re.escape(name)}\s*:", clarification)
    ]
    if false_questions:
        failures.append(
            "Clarification draft asks about already supplied fields: "
            + ", ".join(false_questions)
        )
    found_material = next(
        (item for item in gaps if item["part_number"] == "BRK-204" and "material" in item["name"].lower()),
        None,
    )
    if not found_material or found_material["status"] not in {"found_unconfirmed", "conflicted"}:
        failures.append("BRK-204 material is neither found-unconfirmed nor routed to conflict review")
    missing_coating_range = next(
        (item for item in gaps if item["name"] == "Coating thickness acceptance range"),
        None,
    )
    if not missing_coating_range or missing_coating_range["status"] != "missing":
        failures.append("The genuinely missing coating acceptance range is not identified as open")

    assert not failures, "\n".join(failures)


def test_eml_with_unprocessed_attachment_does_not_report_success(provided_rfq):
    context = provided_rfq["context"]
    client = context["client"]
    headers = context["headers"]
    rfq_id = provided_rfq["rfq_id"]

    message = EmailMessage()
    message["Subject"] = "Attached drawing"
    message["From"] = "engineering@example.invalid"
    message.set_content("The attached drawing is part of this request.")
    message.add_attachment(
        b"PK\x03\x04unsupported",
        maintype="application",
        subtype="zip",
        filename="unsupported-drawing.zip",
    )
    uploaded = client.post(
        f"/api/v1/rfqs/{rfq_id}/documents",
        headers=headers,
        files={"files": ("attachment-test.eml", message.as_bytes(), "message/rfc822")},
    )
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()[0]

    for _ in range(200):
        jobs = client.get(
            "/api/v1/processing/jobs",
            headers=headers,
            params={"limit": 200},
        ).json()["items"]
        job = next((item for item in jobs if item["document_id"] == document["id"]), None)
        if job and job["status"] in {"completed", "failed"}:
            break
        time.sleep(0.05)

    documents = client.get(f"/api/v1/rfqs/{rfq_id}/documents", headers=headers).json()["items"]
    processed = next(item for item in documents if item["id"] == document["id"])
    assert (
        processed["processing_status"] in {"needs_attention", "failed"}
        or processed["extraction_warning"]
    ), "EML attachment was ignored while the document appeared fully processed."
    assert processed["attachment_report"][0]["filename"] == "unsupported-drawing.zip"
    assert processed["attachment_report"][0]["mime_type"] == "application/zip"
    assert processed["attachment_report"][0]["reason"]


def test_false_conditional_checklist_item_does_not_create_a_gap(provided_rfq):
    context = provided_rfq["context"]
    client = context["client"]
    headers = context["headers"]
    rfq_id = provided_rfq["rfq_id"]
    templates = client.get("/api/v1/checklists", headers=headers).json()["items"]
    template = next(item for item in templates if item["process"] == "sheet_metal")

    created = client.post(
        f"/api/v1/checklists/{template['id']}/items",
        headers=headers,
        json={
            "name": "Machining-specific surface finish",
            "field_name": "finish",
            "requirement": "conditional",
            "condition": "process == 'machining'",
            "severity": "warning",
        },
    )
    assert created.status_code == 201, created.text

    gaps = client.get(f"/api/v1/rfqs/{rfq_id}/gaps", headers=headers).json()["items"]
    assert not any(item["name"] == "Machining-specific surface finish" for item in gaps)
