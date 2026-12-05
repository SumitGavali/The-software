import time
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import ChecklistItem, ChecklistTemplate
from app.services.defaults import install_defaults


@pytest.fixture
def provided_rfq(test_context):
    client = test_context["client"]
    headers = test_context["headers"]
    db = test_context["factory"]()
    install_defaults(db, test_context["organisation"].id)
    template = db.scalar(select(ChecklistTemplate).where(
        ChecklistTemplate.organisation_id == test_context["organisation"].id,
        ChecklistTemplate.process == "sheet_metal",
    ))
    db.add(ChecklistItem(
        organisation_id=test_context["organisation"].id,
        template_id=template.id,
        name="Coating thickness acceptance range",
        field_name="coating_thickness",
        requirement="required",
        severity="warning",
        explanation="Confirm the customer's coating thickness acceptance range.",
    ))
    db.commit()
    db.close()

    created = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={
            "customer_id": test_context["customer"].id,
            "customer_rfq_reference": "NSI-26-1187",
            "received_date": "2026-12-03",
            "process": "sheet_metal",
        },
    )
    assert created.status_code == 201, created.text
    rfq_id = created.json()["id"]

    docs_directory = Path(__file__).parents[3] / "testingdocs"
    filenames = [
        "01_Customer_RFQ_Email.pdf",
        "02_Customer_Part_Schedule.xlsx",
        "03_Technical_Specification_Rev02.pdf",
        "04_Drawing_NSI-BRK-204_RevA.pdf",
        "05_Drawing_NSI-BRK-204_RevB.pdf",
        "06_Engineering_Clarification_Email.eml",
    ]
    documents = {}
    content_types = {
        ".eml": "message/rfc822",
        ".pdf": "application/pdf",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
    for filename in filenames:
        path = docs_directory / filename
        response = client.post(
            f"/api/v1/rfqs/{rfq_id}/documents",
            headers=headers,
            files={"files": (filename, path.read_bytes(), content_types[path.suffix])},
        )
        assert response.status_code == 201, response.text
        documents[filename] = response.json()[0]

    for _ in range(200):
        response = client.get("/api/v1/processing/jobs", headers=headers, params={"limit": 200})
        jobs = [job for job in response.json()["items"] if job["rfq_id"] == rfq_id]
        if len(jobs) == len(filenames) and all(job["status"] in {"completed", "failed"} for job in jobs):
            break
        time.sleep(0.05)
    assert len(jobs) == len(filenames), "The supplied RFQ package did not queue all source files."
    assert all(job["status"] == "completed" for job in jobs), jobs
    return {"context": test_context, "rfq_id": rfq_id, "documents": documents}
