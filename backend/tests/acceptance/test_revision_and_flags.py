from sqlalchemy import select

from app.models import CostDriverFlag, CostDriverFlagEvidence, RFQ, SourceDocument
from app.services.pipeline import _evaluate_flags, _read_sources


def test_revision_context_comparison_and_coating_flag_deduplication(provided_rfq):
    context = provided_rfq["context"]
    client = context["client"]
    headers = context["headers"]
    rfq_id = provided_rfq["rfq_id"]
    failures = []

    conflicts = client.get(f"/api/v1/rfqs/{rfq_id}/conflicts", headers=headers).json()["items"]
    quantity_conflict = next(
        (
            item for item in conflicts
            if item["field_name"] == "quantity" and item["part_number"] == "BRK-204"
        ),
        None,
    )
    if not quantity_conflict:
        failures.append("The 500 vs 5,000 quantity contradiction was not detected.")
    elif not {"500", "5000"} <= {item["value"] for item in quantity_conflict["candidates"]}:
        failures.append("The quantity conflict did not preserve both 500 and 5,000 values.")
    revision_conflict = next(
        (
            item for item in conflicts
            if item["field_name"] == "revision"
            and item["status"] in {"open", "needs_review"}
            and {candidate["value"] for candidate in item["candidates"]} >= {"A", "B"}
        ),
        None,
    )
    if revision_conflict:
        failures.append("The superseded Rev A drawing is still treated as an active revision conflict.")

    documents = provided_rfq["documents"]
    comparison = client.post(
        f"/api/v1/rfqs/{rfq_id}/revision-comparisons",
        headers=headers,
        json={
            "from_revision_id": documents["04_Drawing_NSI-BRK-204_RevA.pdf"]["id"],
            "to_revision_id": documents["05_Drawing_NSI-BRK-204_RevB.pdf"]["id"],
        },
    )
    if comparison.status_code != 201:
        failures.append(f"Revision comparison failed: {comparison.status_code} {comparison.text}")
        changes = []
    else:
        result = comparison.json()
        if result["from_document"]["revision"] != "A" or result["to_document"]["revision"] != "B":
            failures.append("Revision comparison did not identify Rev A as baseline and Rev B as target.")
        changes = result["changes"]
        if not any("slot_position" in change["affected_fields"] for change in changes):
            failures.append("The slot-position change was not identified.")
        if not any("tolerance" in change["affected_fields"] for change in changes):
            failures.append("The tolerance change was not identified.")
        mask_change = next(
            (change for change in changes if "MASK BONDING CONTACT FACE" in change["name"].upper()),
            None,
        )
        if not mask_change or mask_change["evidence"]["document_id"] != documents[
            "05_Drawing_NSI-BRK-204_RevB.pdf"
        ]["id"]:
            failures.append("The new Rev B masking requirement lacks change evidence.")

    flags = client.get(f"/api/v1/rfqs/{rfq_id}/flags", headers=headers).json()["items"]
    for part_number in ("BRK-204", "CLP-118"):
        coating_flags = [
            item for item in flags
            if item["part_number"] == part_number and item["category"] == "coating"
        ]
        if len(coating_flags) != 1:
            failures.append(f"{part_number} has {len(coating_flags)} coating flags instead of one.")
        evidence_names = {
            evidence["document_name"]
            for flag in coating_flags
            for evidence in flag["evidences"]
            if evidence and evidence.get("document_name")
        }
        if not evidence_names:
            failures.append(f"{part_number} coating flag has no source evidence.")
        if part_number == "BRK-204" and not {
            "01_Customer_RFQ_Email.pdf",
            "02_Customer_Part_Schedule.xlsx",
        } <= evidence_names:
            failures.append("BRK-204 coating evidence is not linked to both email and part schedule.")
        if part_number == "CLP-118" and "02_Customer_Part_Schedule.xlsx" not in evidence_names:
            failures.append("CLP-118 coating evidence is not linked to the part schedule.")
    assert not failures, "\n".join(failures)


def test_supersession_and_manual_current_drawing_designation_are_audited(provided_rfq):
    context = provided_rfq["context"]
    client = context["client"]
    headers = context["headers"]
    rfq_id = provided_rfq["rfq_id"]
    documents = provided_rfq["documents"]
    revisions = client.get(
        f"/api/v1/rfqs/{rfq_id}/revisions",
        headers=headers,
    ).json()["items"]

    def drawing_revision(filename):
        document = next(item for item in revisions if item["document_name"] == filename)
        return next(item for item in document["revision_labels"] if item["namespace"] == "drawing")

    old_revision = drawing_revision("04_Drawing_NSI-BRK-204_RevA.pdf")
    current_revision = drawing_revision("05_Drawing_NSI-BRK-204_RevB.pdf")
    assert old_revision["status"] == "superseded"
    assert current_revision["status"] == "undesignated"

    comparison = client.post(
        f"/api/v1/rfqs/{rfq_id}/revision-comparisons",
        headers=headers,
        json={
            "from_revision_id": documents["04_Drawing_NSI-BRK-204_RevA.pdf"]["id"],
            "to_revision_id": documents["05_Drawing_NSI-BRK-204_RevB.pdf"]["id"],
        },
    )
    assert comparison.status_code == 201, comparison.text
    comparison_id = comparison.json()["id"]

    designated = client.post(
        f"/api/v1/rfqs/{rfq_id}/revisions/{current_revision['id']}/designate-current",
        headers=headers,
        json={"reason": "The customer explicitly instructed us to quote Rev B."},
    )
    assert designated.status_code == 200, designated.text
    assert designated.json()["status"] == "current"

    reread = client.get(
        f"/api/v1/rfqs/{rfq_id}/revisions",
        headers=headers,
    ).json()["items"]
    assert next(
        item for item in next(
            row for row in reread
            if row["document_name"] == "05_Drawing_NSI-BRK-204_RevB.pdf"
        )["revision_labels"] if item["namespace"] == "drawing"
    )["status"] == "current"
    events = client.get(
        "/api/v1/audit/events",
        headers=headers,
        params={"limit": 200},
    ).json()["items"]
    event = next(
        item for item in events
        if item["action"] == "revision.designated_current"
        and item["target_id"] == current_revision["id"]
    )
    assert event["actor_id"] == context["user"].id
    assert event["reason"] == "The customer explicitly instructed us to quote Rev B."
    assert event["before"]["revisions"]
    assert event["after"]["revision_label"] == "B"
    comparisons = client.get(
        f"/api/v1/rfqs/{rfq_id}/revision-comparisons",
        headers=headers,
    ).json()["items"]
    assert any(item["id"] == comparison_id for item in comparisons)


def test_cost_driver_reprocessing_does_not_duplicate_flags_or_evidence(provided_rfq):
    context = provided_rfq["context"]
    db = context["factory"]()
    rfq = db.scalar(select(RFQ).where(RFQ.id == provided_rfq["rfq_id"]))
    source_names = {"01_Customer_RFQ_Email.pdf", "02_Customer_Part_Schedule.xlsx"}
    documents = db.scalars(select(SourceDocument).where(
        SourceDocument.organisation_id == rfq.organisation_id,
        SourceDocument.rfq_id == rfq.id,
        SourceDocument.original_filename.in_(source_names),
    )).all()

    before_flags = db.scalars(select(CostDriverFlag.id).where(
        CostDriverFlag.organisation_id == rfq.organisation_id,
        CostDriverFlag.rfq_id == rfq.id,
    )).all()
    before_links = db.scalars(select(CostDriverFlagEvidence.id).where(
        CostDriverFlagEvidence.organisation_id == rfq.organisation_id,
        CostDriverFlagEvidence.flag_id.in_(before_flags),
    )).all()
    for document in documents:
        _evaluate_flags(db, rfq, _read_sources(document), document)
    db.commit()
    after_flags = db.scalars(select(CostDriverFlag.id).where(
        CostDriverFlag.organisation_id == rfq.organisation_id,
        CostDriverFlag.rfq_id == rfq.id,
    )).all()
    after_links = db.scalars(select(CostDriverFlagEvidence.id).where(
        CostDriverFlagEvidence.organisation_id == rfq.organisation_id,
        CostDriverFlagEvidence.flag_id.in_(after_flags),
    )).all()
    db.close()

    assert len(after_flags) == len(before_flags)
    assert len(after_links) == len(before_links)
