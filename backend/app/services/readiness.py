from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ChecklistItem,
    ChecklistTemplate,
    ConflictFinding,
    CostDriverFlag,
    ExtractedField,
    GapFinding,
    RFQ,
    SourceDocument,
)


def readiness(db: Session, rfq: RFQ) -> dict:
    blockers: list[str] = []
    documents = db.scalars(
        select(SourceDocument).where(
            SourceDocument.organisation_id == rfq.organisation_id,
            SourceDocument.rfq_id == rfq.id,
        )
    ).all()
    if not documents:
        blockers.append("No source documents have been uploaded")
    elif any(document.processing_status in {"queued", "processing", "failed", "needs_attention"} for document in documents):
        blockers.append("One or more source documents need processing or manual review")
    unreviewed_flags = db.scalar(
        select(CostDriverFlag.id).where(
            CostDriverFlag.organisation_id == rfq.organisation_id,
            CostDriverFlag.rfq_id == rfq.id,
            CostDriverFlag.status == "needs_review",
        ).limit(1)
    )
    if unreviewed_flags:
        blockers.append("One or more requirement flags need review")
    gaps = db.scalars(
        select(GapFinding).where(
            GapFinding.organisation_id == rfq.organisation_id,
            GapFinding.rfq_id == rfq.id,
            GapFinding.status.in_(["open", "needs_review", "uncertain", "unreadable"]),
            GapFinding.requirement.in_(["required", "conditional"]),
        )
    ).all()
    if gaps:
        blockers.append(f"{len(gaps)} unresolved critical checklist gap(s)")
    unconfirmed_candidates = db.scalars(
        select(GapFinding).where(
            GapFinding.organisation_id == rfq.organisation_id,
            GapFinding.rfq_id == rfq.id,
            GapFinding.status == "found_unconfirmed",
            GapFinding.requirement.in_(["required", "conditional"]),
        )
    ).all()
    if unconfirmed_candidates:
        blockers.append(f"{len(unconfirmed_candidates)} required checklist candidate(s) need confirmation")
    conflicts = db.scalars(
        select(ConflictFinding).where(
            ConflictFinding.organisation_id == rfq.organisation_id,
            ConflictFinding.rfq_id == rfq.id,
            ConflictFinding.status.in_(["open", "needs_review"]),
            ConflictFinding.severity == "critical",
        )
    ).all()
    if conflicts:
        blockers.append(f"{len(conflicts)} unresolved critical conflict(s)")
    unreviewed_fields = db.scalar(
        select(ExtractedField.id).where(
            ExtractedField.organisation_id == rfq.organisation_id,
            ExtractedField.rfq_id == rfq.id,
            ExtractedField.status.not_in(["confirmed", "edited"]),
            ExtractedField.field_name.in_(select(ChecklistItem.field_name).join(
                ChecklistTemplate, ChecklistTemplate.id == ChecklistItem.template_id
            ).where(
                ChecklistItem.organisation_id == rfq.organisation_id,
                ChecklistTemplate.process == rfq.process,
                ChecklistTemplate.enabled.is_(True),
                ChecklistItem.enabled.is_(True),
                ChecklistItem.requirement == "required",
                ChecklistItem.field_name.is_not(None),
            )),
        ).limit(1)
    )
    if unreviewed_fields:
        blockers.append("Required extracted fields remain unconfirmed")
    return {
        "is_ready": not blockers,
        "status": "ready_for_quotation" if not blockers else "blocked",
        "blockers": blockers,
    }
