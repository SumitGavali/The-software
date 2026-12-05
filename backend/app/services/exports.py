from pathlib import Path

import pymupdf as fitz
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import (
    AuditEvent,
    ConflictFinding,
    CostDriverFlag,
    CostDriverFlagEvidence,
    Customer,
    EvidenceReference,
    ExportJob,
    ExtractedField,
    GapFinding,
    Part,
    ReviewDecision,
    RFQ,
    RevisionComparison,
    SourceDocument,
    User,
)
from app.services.readiness import readiness


def enqueue_export(job_id: str) -> None:
    from app.services.pipeline import _executor

    _executor.submit(_generate_export, job_id)


def _generate_export(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.get(ExportJob, job_id)
        if not job or job.status == "completed":
            return
        job.status = "processing"
        db.commit()
        stmt = select(RFQ).where(RFQ.organisation_id == job.organisation_id)
        if job.rfq_ids:
            stmt = stmt.where(RFQ.id.in_(job.rfq_ids))
        rfqs = db.scalars(stmt.order_by(RFQ.created_at)).all()
        records = []
        for rfq in rfqs:
            customer = db.get(Customer, rfq.customer_id)
            fields = db.scalars(select(ExtractedField).where(
                ExtractedField.organisation_id == job.organisation_id,
                ExtractedField.rfq_id == rfq.id,
            )).all()
            gaps = db.scalars(select(GapFinding).where(
                GapFinding.organisation_id == job.organisation_id,
                GapFinding.rfq_id == rfq.id,
            )).all()
            conflicts = db.scalars(select(ConflictFinding).where(
                ConflictFinding.organisation_id == job.organisation_id,
                ConflictFinding.rfq_id == rfq.id,
            )).all()
            flags = db.scalars(select(CostDriverFlag).where(
                CostDriverFlag.organisation_id == job.organisation_id,
                CostDriverFlag.rfq_id == rfq.id,
            )).all()
            comparisons = db.scalars(select(RevisionComparison).where(
                RevisionComparison.organisation_id == job.organisation_id,
                RevisionComparison.rfq_id == rfq.id,
            ).order_by(RevisionComparison.created_at)).all()
            flag_links = db.scalars(select(CostDriverFlagEvidence).where(
                CostDriverFlagEvidence.organisation_id == job.organisation_id,
                CostDriverFlagEvidence.flag_id.in_([flag.id for flag in flags] or [""]),
            )).all()
            evidence_ids = {
                field.evidence_id for field in fields if field.evidence_id
            }
            evidence_ids.update(
                evidence_id for gap in gaps
                for evidence_id in ([gap.evidence_id] + list(gap.evidence_ids or []))
                if evidence_id
            )
            evidence_ids.update(link.evidence_id for link in flag_links)
            evidence_ids.update(flag.evidence_id for flag in flags if flag.evidence_id)
            evidence_rows = db.scalars(select(EvidenceReference).where(
                EvidenceReference.organisation_id == job.organisation_id,
                EvidenceReference.id.in_(evidence_ids or [""]),
            )).all()
            evidence_map = {item.id: item for item in evidence_rows}
            target_ids = {
                rfq.id,
                *(item.id for item in fields),
                *(item.id for item in gaps),
                *(item.id for item in conflicts),
                *(item.id for item in flags),
            }
            audit_rows = db.scalars(select(AuditEvent).where(
                AuditEvent.organisation_id == job.organisation_id,
                AuditEvent.target_id.in_(target_ids),
            ).order_by(AuditEvent.created_at)).all()
            review_rows = db.scalars(select(ReviewDecision).where(
                ReviewDecision.organisation_id == job.organisation_id,
                ReviewDecision.rfq_id == rfq.id,
            ).order_by(ReviewDecision.created_at)).all()
            parts = db.scalars(select(Part).where(
                Part.organisation_id == job.organisation_id,
                Part.rfq_id == rfq.id,
            )).all()
            documents = db.scalars(select(SourceDocument).where(
                SourceDocument.organisation_id == job.organisation_id,
                SourceDocument.rfq_id == rfq.id,
            )).all()
            target_labels = {rfq.id: f"RFQ {rfq.customer_rfq_reference}"}
            target_labels.update({item.id: item.field_name for item in fields})
            target_labels.update({item.id: item.name for item in gaps})
            target_labels.update({item.id: item.field_name for item in conflicts})
            target_labels.update({item.id: item.name for item in flags})
            target_labels.update({item.id: item.original_filename for item in documents})
            target_labels.update({item.id: "Revision comparison" for item in comparisons})
            actor_ids = {
                item.actor_id for item in audit_rows + review_rows if item.actor_id
            }
            actor_names = {
                actor_id: (db.get(User, actor_id).full_name if db.get(User, actor_id) else "User")
                for actor_id in actor_ids
            }
            records.append({
                "rfq": rfq, "customer": customer, "fields": fields, "gaps": gaps,
                "conflicts": conflicts, "flags": flags, "audit": audit_rows,
                "comparisons": comparisons, "flag_links": flag_links,
                "evidence_map": evidence_map,
                "review_decisions": review_rows,
                "target_labels": target_labels,
                "actor_names": actor_names,
                "readiness": readiness(db, rfq),
                "parts": parts,
                "documents": documents,
            })
        storage = get_settings().storage_path
        export_path = storage / "exports" / f"{job.id}.{job.format}"
        export_path.parent.mkdir(parents=True, exist_ok=True)
        if job.format == "xlsx":
            _write_excel(export_path, records, job.include_unresolved)
        else:
            _write_pdf(export_path, records, job.include_unresolved)
        job.storage_key = f"exports/{job.id}.{job.format}"
        job.status = "completed"
        db.commit()
    except Exception as exc:
        db.rollback()
        job = db.get(ExportJob, job_id)
        if job:
            job.status = "failed"
            job.error = str(exc)[:1000]
            db.commit()
    finally:
        db.close()


def _evidence_text(data: dict, evidence_ids: list[str | None]) -> str:
    documents = {item.id: item for item in data["documents"]}
    items = []
    for evidence_id in dict.fromkeys(item for item in evidence_ids if item):
        evidence = data["evidence_map"].get(evidence_id)
        if not evidence:
            continue
        source = documents.get(evidence.document_id)
        location = source.original_filename if source else "Source document"
        if evidence.page is not None:
            location += f", p. {evidence.page}"
        if evidence.sheet:
            location += f", sheet {evidence.sheet}"
        if evidence.cell:
            location += f", cell {evidence.cell}"
        if evidence.bbox:
            location += f", region {evidence.bbox}"
        if evidence.excerpt:
            location += f": {evidence.excerpt[:320]}"
        items.append(location)
    return " | ".join(items)


def _part_maps(data: dict) -> tuple[dict, dict]:
    parts = {item.id: item for item in data["parts"]}
    documents = {item.id: item for item in data["documents"]}
    return parts, documents


def _part_description(data: dict, part: Part) -> str:
    candidates = [
        item for item in data["fields"]
        if item.part_id == part.id and item.field_name == "description"
        and item.association_status == "matched" and item.raw_value
    ]
    distinct = {item.raw_value for item in candidates}
    if len(distinct) == 1:
        statuses = {item.status for item in candidates}
        status = next(iter(statuses)) if len(statuses) == 1 else "mixed review states"
        return f"{next(iter(distinct))} [{status}]"
    if len(distinct) > 1:
        return "Conflicting description candidates; review the field rows."
    return "Not provided"


def _field_part(data: dict, field: ExtractedField) -> tuple[str, str, str]:
    parts, _ = _part_maps(data)
    if field.field_scope == "part" and field.association_status == "matched" and field.part_id in parts:
        part = parts[field.part_id]
        return part.part_number or "Part number unavailable", part.drawing_number or "", _part_description(data, part)
    if field.field_scope == "rfq" and field.association_status == "rfq_level":
        return "RFQ-level", "", ""
    return "Needs review (association)", "", ""


def _write_excel(path: Path, records: list[dict], include_unresolved: bool) -> None:
    workbook = Workbook()
    summary_sheet = workbook.active
    summary_sheet.title = "RFQ Summary"
    summary_sheet.append([
        "RFQ reference", "Customer", "Process", "Received", "Due", "Lifecycle",
        "Processing", "Readiness", "Readiness blockers",
    ])
    parts_sheet = workbook.create_sheet("Parts and Fields")
    parts_sheet.append([
        "RFQ", "Part number", "Drawing number", "Description", "Field",
        "Candidate value", "Review status", "Association", "Revision context", "Evidence",
    ])
    findings_sheet = workbook.create_sheet("Review Findings")
    findings_sheet.append([
        "RFQ", "Part number", "Drawing number", "Finding type", "Field or requirement",
        "Candidate value", "Review status", "Severity", "Evidence", "Explanation", "Reviewer decision or reason",
    ])
    revisions_sheet = workbook.create_sheet("Revision Comparisons")
    revisions_sheet.append([
        "RFQ", "Part number", "From document", "From revision", "To document",
        "To revision", "Change type", "Change detail", "Affected fields", "Evidence / uncertainty",
    ])
    audit_sheet = workbook.create_sheet("Review Audit")
    audit_sheet.append(["RFQ", "Timestamp", "Actor", "Action", "Target", "Reason", "Before", "After"])

    hidden_states = {"resolved", "dismissed", "confirmed", "not_applicable"}
    for data in records:
        rfq = data["rfq"]
        summary = data["readiness"]
        parts, documents = _part_maps(data)
        summary_sheet.append([
            rfq.customer_rfq_reference,
            data["customer"].name if data["customer"] else "",
            rfq.process, rfq.received_date, rfq.due_date or "",
            rfq.lifecycle_status, rfq.processing_status, summary["status"],
            "; ".join(summary["blockers"]),
        ])
        for part in sorted(data["parts"], key=lambda item: (item.part_number or "", item.drawing_number or "")):
            part_fields = [item for item in data["fields"] if item.part_id == part.id
                           and item.association_status == "matched"]
            if not part_fields:
                parts_sheet.append([
                    rfq.customer_rfq_reference, part.part_number or "", part.drawing_number or "",
                    _part_description(data, part), "", "", "", "matched", "", "",
                ])
            for item in part_fields:
                evidence = _evidence_text(data, [item.evidence_id])
                parts_sheet.append([
                    rfq.customer_rfq_reference, part.part_number or "", part.drawing_number or "",
                    _part_description(data, part), item.field_name, item.raw_value or "", item.status,
                    item.association_status,
                    " / ".join(value for value in (item.revision_namespace, item.revision_label) if value),
                    evidence,
                ])
        for item in data["fields"]:
            if item.association_status == "matched":
                continue
            part_number, drawing_number, description = _field_part(data, item)
            parts_sheet.append([
                rfq.customer_rfq_reference, part_number, drawing_number, description,
                item.field_name, item.raw_value or "", item.status,
                item.association_status,
                " / ".join(value for value in (item.revision_namespace, item.revision_label) if value),
                _evidence_text(data, [item.evidence_id]),
            ])

        for gap in data["gaps"]:
            if not include_unresolved and gap.status not in hidden_states:
                continue
            part = parts.get(gap.part_id)
            findings_sheet.append([
                rfq.customer_rfq_reference, part.part_number if part else "RFQ-level",
                part.drawing_number if part else "", "Gap / requirement",
                gap.name, gap.resolved_value or "", gap.status, gap.severity,
                _evidence_text(data, [gap.evidence_id, *(gap.evidence_ids or [])]),
                gap.explanation or "", gap.reason or "",
            ])
        for conflict in data["conflicts"]:
            if conflict.status == "not_applicable":
                continue
            if not include_unresolved and conflict.status not in hidden_states:
                continue
            part = parts.get(conflict.part_id)
            candidates = conflict.candidates or [{}]
            for candidate in candidates:
                candidate_evidence = candidate.get("excerpt") or ""
                location = ", ".join(str(candidate.get(key)) for key in
                                     ("document_name", "page", "sheet", "cell") if candidate.get(key))
                findings_sheet.append([
                    rfq.customer_rfq_reference,
                    part.part_number if part else (candidate.get("part_number") or "RFQ-level"),
                    part.drawing_number if part else (candidate.get("drawing_number") or ""),
                    "Conflict", conflict.field_name, candidate.get("value") or "",
                    conflict.status, conflict.severity,
                    f"{location}: {candidate_evidence}".strip(": "),
                    "Candidate values differ within the same part and revision context.",
                    conflict.reason or "",
                ])
        for flag in data["flags"]:
            if not include_unresolved and flag.status not in hidden_states:
                continue
            part = parts.get(flag.part_id)
            flag_evidence_ids = [
                link.evidence_id for link in data["flag_links"] if link.flag_id == flag.id
            ]
            flag_evidence_ids.append(flag.evidence_id)
            findings_sheet.append([
                rfq.customer_rfq_reference, part.part_number if part else "RFQ-level",
                part.drawing_number if part else "", "Cost driver",
                flag.name, flag.requirement_key, flag.status, flag.severity,
                _evidence_text(data, flag_evidence_ids),
                flag.explanation or "",
                flag.caveat or ("Stale after revision change" if flag.stale else ""),
            ])

        for comparison in data["comparisons"]:
            changes = comparison.changes or []
            from_doc = documents.get(comparison.from_document_id)
            to_doc = documents.get(comparison.to_document_id)
            part = parts.get(comparison.part_id)
            if not changes:
                revisions_sheet.append([
                    rfq.customer_rfq_reference, part.part_number if part else "Needs review",
                    from_doc.original_filename if from_doc else "", comparison.from_revision_label or "",
                    to_doc.original_filename if to_doc else "", comparison.to_revision_label or "",
                    comparison.status, "No text or visual changes detected.",
                    "", comparison.warning or "",
                ])
            for change in changes:
                evidence = change.get("evidence") or {}
                revisions_sheet.append([
                    rfq.customer_rfq_reference, part.part_number if part else "Needs review",
                    from_doc.original_filename if from_doc else "", comparison.from_revision_label or "",
                    to_doc.original_filename if to_doc else "", comparison.to_revision_label or "",
                    change.get("status", ""), change.get("name", ""),
                    ", ".join(change.get("affected_fields") or []),
                    f"{evidence.get('document_name', '')} p. {evidence.get('page', '')}: "
                    f"{evidence.get('excerpt', '')} {comparison.warning or ''}".strip(),
                ])
        for event in data["audit"]:
            audit_sheet.append([
                rfq.customer_rfq_reference, event.created_at.isoformat(),
                data["actor_names"].get(event.actor_id, "System"),
                event.action, data["target_labels"].get(event.target_id, event.target_type), event.reason or "",
                str(event.before or ""), str(event.after or ""),
            ])
        for decision in data["review_decisions"]:
            audit_sheet.append([
                rfq.customer_rfq_reference, decision.created_at.isoformat(),
                data["actor_names"].get(decision.actor_id, "User"),
                decision.action, data["target_labels"].get(decision.target_id, decision.target_type), decision.reason or "",
                str(decision.before or ""), str(decision.after or ""),
            ])

    header_fill = PatternFill("solid", fgColor="17365D")
    header_font = Font(color="FFFFFF", bold=True)
    line = Side(style="thin", color="D9E2F3")
    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        sheet.sheet_view.showGridLines = False
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.row_dimensions[1].height = 32
        for row in sheet.iter_rows(min_row=2):
            max_length = 0
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cell.border = Border(bottom=line)
                max_length = max(max_length, len(str(cell.value or "")))
            sheet.row_dimensions[row[0].row].height = min(90, max(24, 15 * ((max_length // 70) + 1)))
        for column in sheet.columns:
            values = [len(str(cell.value or "")) for cell in list(column)[:100]]
            width = min(max(max(values, default=12) + 2, 12), 52)
            sheet.column_dimensions[column[0].column_letter].width = width
    workbook.save(path)


def _write_pdf(path: Path, records: list[dict], include_unresolved: bool) -> None:
    import textwrap

    document = fitz.open()
    page = None
    y = 0

    def new_page():
        nonlocal page, y
        page = document.new_page(width=595, height=842)
        page.draw_rect(fitz.Rect(0, 0, 595, 34), color=(0.09, 0.20, 0.34), fill=(0.09, 0.20, 0.34))
        page.insert_text((42, 23), "RFQ INTELLIGENCE DESK  |  REVIEW HANDOFF", fontsize=9, color=(1, 1, 1))
        y = 54

    def write(text: str, size: int = 9, color=(0.16, 0.20, 0.25), bold: bool = False, indent: int = 0):
        nonlocal page, y
        if page is None:
            new_page()
        width = 510 - indent
        chars = max(18, int(width / (size * 0.53)))
        lines = textwrap.wrap(str(text), width=chars, break_long_words=True, break_on_hyphens=True) or [""]
        for line_text in lines:
            line_height = size * 1.45
            if y + line_height > 794:
                new_page()
            page.insert_text(
                (42 + indent, y + size), line_text,
                fontsize=size, fontname="hebo" if bold else "helv", color=color,
            )
            y += line_height

    def section(title: str):
        nonlocal page, y
        if page is None:
            new_page()
        y += 6
        if y + 24 > 794:
            new_page()
        page.draw_line((42, y), (553, y), color=(0.75, 0.81, 0.87), width=0.7)
        y += 5
        write(title, 11, (0.09, 0.20, 0.34), True)
        y += 2

    for data in records:
        rfq = data["rfq"]
        summary = data["readiness"]
        parts, documents = _part_maps(data)
        write(f"RFQ {rfq.customer_rfq_reference}", 17, (0.09, 0.20, 0.34), True)
        write(f"Customer: {data['customer'].name if data['customer'] else 'Not provided'}  |  Process: {rfq.process}")
        write(f"Received: {rfq.received_date}  |  Due: {rfq.due_date or 'Not provided'}")
        write(f"Lifecycle: {rfq.lifecycle_status}  |  Processing: {rfq.processing_status}  |  Readiness: {summary['status']}", bold=True)
        if summary["blockers"]:
            write("READINESS BLOCKERS: " + "; ".join(summary["blockers"]), 9, (0.68, 0.16, 0.13), True)

        for part in sorted(data["parts"], key=lambda item: (item.part_number or "", item.drawing_number or "")):
            section(f"PART {part.part_number or 'Part number unavailable'}")
            write(f"Drawing: {part.drawing_number or 'Not provided'}  |  Description: {_part_description(data, part)}")
            part_fields = [item for item in data["fields"] if item.part_id == part.id
                           and item.association_status == "matched"]
            for item in part_fields:
                revision = " / ".join(value for value in (item.revision_namespace, item.revision_label) if value)
                evidence = _evidence_text(data, [item.evidence_id])
                write(f"{item.field_name.replace('_', ' ').title()}: {item.raw_value or 'No candidate'} "
                      f"[{item.status}; {item.association_status}]"
                      + (f"  |  Revision: {revision}" if revision else ""), indent=8)
                if evidence:
                    write("Evidence: " + evidence, 8, (0.32, 0.37, 0.42), indent=16)

        unassociated = [item for item in data["fields"] if item.association_status != "matched"]
        if unassociated:
            section("RFQ-LEVEL AND UNASSOCIATED CANDIDATES")
            for item in unassociated:
                write(f"{item.field_name.replace('_', ' ').title()}: {item.raw_value or 'No candidate'} "
                      f"[{item.status}; {item.association_status}; scope {item.field_scope}]", indent=8)
                evidence = _evidence_text(data, [item.evidence_id])
                if evidence:
                    write("Evidence: " + evidence, 8, (0.32, 0.37, 0.42), indent=16)

        section("CHECKLIST AND GAPS")
        visible_gaps = [
            item for item in data["gaps"]
            if include_unresolved or item.status not in {"open", "needs_review", "uncertain", "unreadable", "conflicting"}
        ]
        if not visible_gaps:
            write("No checklist findings to report.", 8)
        for gap in visible_gaps:
            part = parts.get(gap.part_id)
            part_label = part.part_number if part else "RFQ-level"
            status_note = (
                "found_unconfirmed (candidate found; not missing)"
                if gap.status == "found_unconfirmed" else gap.status
            )
            write(f"{part_label} | {gap.name} [{gap.requirement}/{gap.severity}] - {status_note}", indent=8)
            if gap.resolved_value:
                write(f"Candidate value: {gap.resolved_value}", indent=16)
            if gap.explanation or gap.reason:
                write(gap.reason or gap.explanation or "", 8, indent=16)
            evidence = _evidence_text(data, [gap.evidence_id, *(gap.evidence_ids or [])])
            if evidence:
                write("Evidence: " + evidence, 8, (0.32, 0.37, 0.42), indent=16)

        section("CONFLICTS AND COST-DRIVER FLAGS")
        shown_conflicts = [item for item in data["conflicts"] if item.status != "not_applicable"]
        if not include_unresolved:
            shown_conflicts = [item for item in shown_conflicts if item.status not in {"open", "needs_review"}]
        for conflict in shown_conflicts:
            part = parts.get(conflict.part_id)
            label = part.part_number if part else "RFQ-level"
            write(f"CONFLICT | {label} | {conflict.field_name} [{conflict.severity}/{conflict.status}]", 9,
                  (0.68, 0.16, 0.13), True, indent=8)
            for candidate in conflict.candidates:
                evidence_text = ", ".join(str(candidate.get(key)) for key in
                                          ("document_name", "page", "sheet", "cell") if candidate.get(key))
                write(f"Candidate: {candidate.get('value', '')} | {evidence_text} | "
                      f"{candidate.get('excerpt', '')}", 8, indent=16)
        for flag in data["flags"]:
            if not include_unresolved and flag.status in {"open", "needs_review", "caveat_added"}:
                continue
            part = parts.get(flag.part_id)
            label = part.part_number if part else "RFQ-level"
            write(f"FLAG | {label} | {flag.name} [{flag.severity}/{flag.status}]"
                  + (" [stale after revision]" if flag.stale else ""), indent=8)
            if flag.explanation or flag.caveat:
                write(flag.caveat or flag.explanation or "", 8, indent=16)
            evidence_ids = [
                link.evidence_id for link in data["flag_links"] if link.flag_id == flag.id
            ]
            evidence_ids.append(flag.evidence_id)
            evidence = _evidence_text(data, evidence_ids)
            if evidence:
                write("Evidence: " + evidence, 8, (0.32, 0.37, 0.42), indent=16)

        section("REVISION COMPARISONS")
        if not data["comparisons"]:
            write("No revision comparisons recorded.", 8)
        for comparison in data["comparisons"]:
            from_doc = documents.get(comparison.from_document_id)
            to_doc = documents.get(comparison.to_document_id)
            part = parts.get(comparison.part_id)
            write(
                f"{part.part_number if part else 'Part needs review'} | "
                f"{from_doc.original_filename if from_doc else 'Source unavailable'} "
                f"({comparison.from_revision_label or 'revision unknown'}) -> "
                f"{to_doc.original_filename if to_doc else 'Source unavailable'} "
                f"({comparison.to_revision_label or 'revision unknown'})"
            )
            for change in comparison.changes or []:
                fields = ", ".join(change.get("affected_fields") or []) or "not determined"
                write(f"{change.get('status', 'change')}: {change.get('name', '')} "
                      f"| affected fields: {fields}", 8, indent=8)
            if comparison.warning:
                write("Uncertainty: " + comparison.warning, 8, (0.55, 0.32, 0.10), indent=8)

        section("SOURCE DOCUMENTS AND REVIEW HISTORY")
        write("Documents: " + (", ".join(item.original_filename for item in data["documents"]) or "None"))
        for decision in data["review_decisions"]:
            write(f"{decision.created_at.isoformat()} | {data['actor_names'].get(decision.actor_id, 'User')} | "
                  f"{decision.action} "
                  f"{decision.target_type} | {decision.reason or 'No reason recorded'}", 8, indent=8)
        y += 16

    if not records:
        new_page()
        write("No RFQ records were selected for export.", 12, bold=True)
    document.save(path, garbage=4, deflate=True)
    document.close()
