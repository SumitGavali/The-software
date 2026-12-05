import time
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook


def test_historical_quotes_review_audit_and_export_follow_saved_decisions(provided_rfq):
    context = provided_rfq["context"]
    client = context["client"]
    headers = context["headers"]
    rfq_id = provided_rfq["rfq_id"]
    history_path = Path(__file__).parents[3] / "testingdocs" / "07_Historical_Quote_History.xlsx"

    preview = client.post(
        "/api/v1/quote-history/imports/preview",
        headers=headers,
        files={
            "file": (
                history_path.name,
                history_path.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert preview.status_code == 200, preview.text
    mappings = {
        "quote_reference": "Quote Ref",
        "quote_date": "Quote Date",
        "customer": "Customer",
        "part_number": "Part Number",
        "description": "Description",
        "material": "Material",
        "process": "Process",
        "quantity": "Quantity",
        "recorded_price": "Recorded Unit Price",
        "currency": "Currency",
        "outcome": "Outcome",
        "assumptions": "Assumptions",
    }
    imported = client.post(
        f"/api/v1/quote-history/imports/{preview.json()['id']}/confirm",
        headers=headers,
        json={"mappings": mappings},
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["imported"] == 5

    matches = client.get(f"/api/v1/rfqs/{rfq_id}/similar-quotes", headers=headers).json()["items"]
    exact = next((item for item in matches if item["part_number"] == "BRK-204"), None)
    assert exact and exact["historical_only"] is True
    assert Decimal(exact["recorded_price"]) == Decimal("186.5")
    assert exact["currency"] == "INR"
    assert not any(item["field_name"] in {"price", "recorded_price"} for item in
                   client.get(f"/api/v1/rfqs/{rfq_id}/extractions", headers=headers).json()["items"])

    fields = client.get(f"/api/v1/rfqs/{rfq_id}/extractions", headers=headers).json()["items"]
    material = next(
        item for item in fields
        if item["part_number"] == "BRK-204"
        and item["field_name"] == "material"
        and item["value"] == "AISI 304"
    )
    decision = client.post(
        f"/api/v1/review/fields/{material['id']}/decision",
        headers=headers,
        json={"action": "confirm", "reason": "Verified against the customer part schedule."},
    )
    assert decision.status_code == 200, decision.text
    reread = client.get(f"/api/v1/rfqs/{rfq_id}/extractions", headers=headers).json()["items"]
    assert next(item for item in reread if item["id"] == material["id"])["status"] == "confirmed"
    events = client.get("/api/v1/audit/events", headers=headers, params={"limit": 200}).json()["items"]
    assert any(
        item["action"] == "review.confirm" and item["target_id"] == material["id"]
        for item in events
    )

    export = client.post(
        "/api/v1/exports",
        headers=headers,
        json={"format": "xlsx", "rfq_ids": [rfq_id], "include_unresolved": True},
    )
    assert export.status_code == 202, export.text
    export_id = export.json()["id"]
    for _ in range(200):
        job = client.get(f"/api/v1/exports/{export_id}", headers=headers).json()
        if job["status"] in {"completed", "failed"}:
            break
        time.sleep(0.05)
    assert job["status"] == "completed", job
    download = client.get(f"/api/v1/exports/{export_id}/download", headers=headers)
    assert download.status_code == 200
    workbook = load_workbook(BytesIO(download.content), data_only=True)
    rows = list(workbook["Parts and Fields"].iter_rows(values_only=True))
    assert any(
        row[1] == "BRK-204" and row[4] == "material" and row[5] == "AISI 304" and row[6] == "confirmed"
        for row in rows
    )
