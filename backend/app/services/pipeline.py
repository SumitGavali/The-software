import binascii
import csv
import hashlib
import io
import mimetypes
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from pathlib import Path
from uuid import uuid4

import pymupdf as fitz
from openpyxl import load_workbook
from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import (
    AuditEvent,
    ChecklistItem,
    ChecklistTemplate,
    ConflictFinding,
    CostDriverFlag,
    CostDriverFlagEvidence,
    CostDriverRule,
    DocumentPage,
    EvidenceReference,
    ExtractedField,
    GapFinding,
    Notification,
    Organisation,
    Part,
    PartRevision,
    ProcessingJob,
    ReviewDecision,
    RFQ,
    RevisionSupersession,
    SourceDocument,
    utcnow,
)
from fastapi import HTTPException

from app.services.readiness import readiness
from app.services.storage import ALLOWED_EXTENSIONS, safe_filename, store_content

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rfq-job")
_active_lock = threading.Lock()
_active_jobs: set[str] = set()
_rfq_processing_locks: dict[str, threading.Lock] = {}

FIELD_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "part_number": ("part", "part number", "part no", "part #", "pn", "item number", "item no"),
    "drawing_number": ("drawing", "drawing number", "drawing no", "drawing #", "drg no", "drg number"),
    "description": ("description", "part description", "item description"),
    "revision": ("revision", "rev", "drawing revision", "specification revision", "spec revision"),
    "quantity": (
        "quantity", "qty", "order quantity", "order qty", "requested quantity",
        "required quantity", "total quantity", "requested qty",
    ),
    "material": ("material", "material grade", "material / grade", "material and grade", "grade"),
    "thickness": ("thickness", "thickness mm", "thickness (mm)", "sheet thickness", "gauge"),
    "slot_position": ("slot position", "slot center", "slot centre"),
    "finish": ("finish", "surface finish", "coating", "plating"),
    "tolerance": ("tolerance", "tol"),
    "delivery": ("delivery", "required delivery", "delivery requirement", "lead time"),
    "standards": ("standard", "standards", "specification"),
    "certification": ("certificate", "certification", "material cert", "mill cert"),
    "inspection": ("inspection", "inspection requirement", "fai", "first article"),
    "packing": ("packing", "packaging", "packing requirement"),
}
RFQ_LEVEL_FIELDS = {"delivery", "standards"}
REVISION_CONTEXT_FIELDS = {
    "description", "drawing_number", "material", "thickness", "finish",
    "slot_position", "tolerance", "certification", "inspection", "packing",
}
QUANTITY_PATTERNS = (
    re.compile(
        r"\b(?:requested|required|order|total)?\s*(?:quantity|qty)\s*"
        r"(?:(?:is|of)\s+|[:=\-]\s*)"
        r"(?P<value>\d{1,3}(?:,\d{3})+|\d+)(?:\s*(?:pcs?|pieces?|nos?))?\b",
        re.I,
    ),
    re.compile(
        r"\b(?P<value>\d{1,3}(?:,\d{3})+|\d+)\s*(?:pieces?|pcs?|nos?)\b",
        re.I,
    ),
)
NATURAL_LANGUAGE_PATTERNS = (
    (
        "material",
        re.compile(r"\bmaterial\s+(?:shall\s+be|is)\s+(?P<value>[^.;\n]+)", re.I),
    ),
    (
        "thickness",
        re.compile(
            r"\b(?P<value>\d+(?:\.\d+)?\s*(?:mm|millimet(?:er|re)s?))\s*"
            r"(?:thk|thickness)\b",
            re.I,
        ),
    ),
)


@dataclass(frozen=True)
class SourceSlice:
    text: str
    page: int | None
    sheet: str | None
    cell: str | None
    method: str
    source_type: str
    row_values: tuple[tuple[str, str, str], ...] = ()
    line_boxes: tuple[tuple[str, tuple[float, float, float, float]], ...] = ()


@dataclass(frozen=True)
class FieldCandidate:
    field_name: str
    value: str
    excerpt: str
    cell: str | None
    revision_namespace: str | None = None
    bbox: list[float] | None = None
    line_index: int | None = None


def _read_sources(document: SourceDocument) -> list[SourceSlice]:
    path = get_settings().storage_path / document.storage_key
    content = path.read_bytes()
    extension = Path(document.original_filename).suffix.lower()
    sources: list[SourceSlice] = []
    if extension == ".pdf":
        pdf = fitz.open(stream=content, filetype="pdf")
        for index, page in enumerate(pdf):
            text = page.get_text("text")
            line_boxes = tuple(
                (
                    "".join(span.get("text", "") for span in line.get("spans", [])).strip(),
                    tuple(float(value) for value in line.get("bbox", block.get("bbox", (0, 0, 0, 0)))),
                )
                for block in page.get_text("dict").get("blocks", [])
                if block.get("type") == 0
                for line in block.get("lines", [])
                if line.get("spans")
            )
            sources.append(SourceSlice(text, index + 1, None, None, "pdf_text", "pdf", line_boxes=line_boxes))
        pdf.close()
    elif extension == ".xlsx":
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        for sheet in workbook.worksheets:
            worksheet_rows = sheet.iter_rows()
            header_row = None
            for candidate_row in worksheet_rows:
                recognized = {
                    field_name
                    for cell in candidate_row
                    if cell.value is not None
                    for field_name in [_field_for_header(str(cell.value).strip())]
                    if field_name
                }
                if "part_number" in recognized or "drawing_number" in recognized or len(recognized) >= 2:
                    header_row = candidate_row
                    break
            if header_row is None:
                continue
            headers = [
                str(cell.value).strip() if cell.value is not None else f"Column {index + 1}"
                for index, cell in enumerate(header_row)
            ]
            for row in worksheet_rows:
                values = tuple(
                    (headers[index], str(cell.value).strip(), cell.coordinate)
                    for index, cell in enumerate(row)
                    if cell.value is not None and str(cell.value).strip()
                )
                if values:
                    excerpt = " | ".join(f"{header}: {value}" for header, value, _ in values)
                    sources.append(SourceSlice(
                        excerpt, None, sheet.title, ",".join(cell for _, _, cell in values),
                        "spreadsheet", "spreadsheet", values,
                    ))
        workbook.close()
    elif extension == ".csv":
        decoded = content.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(decoded))
        headers = next(reader, [])
        from openpyxl.utils import get_column_letter

        for row_number, row in enumerate(reader, start=2):
            values = tuple(
                (
                    headers[index].strip() if index < len(headers) else f"Column {index + 1}",
                    value.strip(),
                    f"{get_column_letter(index + 1)}{row_number}",
                )
                for index, value in enumerate(row) if value.strip()
            )
            excerpt = " | ".join(f"{header}: {value}" for header, value, _ in values)
            if excerpt:
                sources.append(SourceSlice(excerpt, None, "CSV", ",".join(cell for _, _, cell in values),
                                           "spreadsheet", "spreadsheet", values))
    elif extension == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(content)
        text = f"Subject: {message.get('subject', '')}\nFrom: {message.get('from', '')}\nDate: {message.get('date', '')}\n"
        body = message.get_body(preferencelist=("plain",))
        if body:
            text += body.get_content()
        sources.append(SourceSlice(text[:100_000], None, None, None, "email", "email"))
    elif extension in {".msg"}:
        raise ValueError("MSG parsing is not installed; export the message as EML to process it.")
    elif extension in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
        raise ValueError("OCR is disabled; image-only sources require configured OCR before extraction.")
    else:
        raise ValueError("No parser is available for this file type.")
    return sources


def _normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def _normalise_header(value: str) -> str:
    return _normalise(value.replace("#", " number "))


def _field_for_header(header: str) -> str | None:
    normalized = _normalise_header(header)
    for field_name, aliases in FIELD_HEADER_ALIASES.items():
        if normalized in {_normalise_header(alias) for alias in aliases}:
            return field_name
    return None


def _revision_namespace(label: str, source: SourceSlice, document: SourceDocument) -> str | None:
    normalized = _normalise_header(label)
    if normalized in {"drawingrevision", "drawingrev"}:
        return "drawing"
    if normalized in {"specificationrevision", "specrevision"}:
        return "specification"
    if normalized not in {"revision", "rev"}:
        return None
    if source.source_type == "spreadsheet":
        if any(_field_for_header(header) == "drawing_number" for header, _, _ in source.row_values):
            return "drawing"
        return "part"
    context = f"{document.original_filename} {source.text}".casefold()
    if re.search(r"\b(?:drawing|drg|print)\b", context):
        return "drawing"
    if re.search(r"\b(?:specification|spec)\b", context):
        return "specification"
    return None


def _clean_candidate(field_name: str, value: str) -> str:
    value = value.strip().strip(" \t|;,")
    if field_name in {"part_number", "drawing_number", "revision"}:
        match = re.match(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,79}", value)
        return match.group(0) if match else ""
    if field_name == "quantity":
        match = re.match(r"\d{1,3}(?:,\d{3})+|\d+", value)
        return match.group(0) if match else ""
    if field_name == "thickness":
        match = re.match(r"\d+(?:\.\d+)?\s*(?:mm|millimet(?:er|re)s?|in(?:ch)?|ga(?:uge)?)?", value, re.I)
        return match.group(0).strip() if match else ""
    if field_name == "certification":
        standard = re.search(r"\bEN\s*10204\s*[23]\.1\b", value, re.I)
        if standard:
            return standard.group(0)
        value = re.split(r"\s+(?:with|including)\s*$", value, maxsplit=1, flags=re.I)[0]
    if field_name == "inspection":
        value = re.split(r"\s+and\s+(?:packing|packaging)\b", value, maxsplit=1, flags=re.I)[0]
        value = re.split(r"\s+for the\b", value, maxsplit=1, flags=re.I)[0]
    if field_name == "finish":
        value = re.split(r"\s+and\s+packing\b", value, maxsplit=1, flags=re.I)[0]
        value = re.split(r"\.\s+", value, maxsplit=1)[0]
    return value.strip().rstrip(" ,;.")


def _source_candidates(source: SourceSlice, document: SourceDocument) -> list[FieldCandidate]:
    candidates: list[FieldCandidate] = []
    if source.row_values:
        for header, raw_value, cell in source.row_values:
            field_name = _field_for_header(header)
            if not field_name:
                continue
            value = _clean_candidate(field_name, raw_value)
            if (
                field_name == "thickness"
                and re.search(r"\bmm\b", header, re.I)
                and value
                and not re.search(r"\b(?:mm|in(?:ch)?|ga(?:uge)?)\b", value, re.I)
            ):
                value = f"{value} mm"
            if value:
                candidates.append(FieldCandidate(
                    field_name, value, source.text, cell,
                    _revision_namespace(header, source, document) if field_name == "revision" else None,
                ))
        return candidates

    label_lookup = {
        _normalise_header(alias): field_name
        for field_name, aliases in FIELD_HEADER_ALIASES.items()
        for alias in aliases
    }
    labels = sorted(label_lookup, key=len, reverse=True)
    label_pattern = re.compile(
        r"^\s*(?P<label>[A-Za-z][A-Za-z0-9 #/()._-]*?)\s*(?::|=|[-–])\s*(?P<value>.*?)\s*$"
    )
    line_box_lookup = {
        re.sub(r"\s+", " ", line.casefold()).strip(): list(box)
        for line, box in source.line_boxes
    }
    for line_index, line in enumerate(source.text.splitlines()):
        line = line.strip()
        if not line:
            continue
        for segment in (item.strip() for item in re.split(r"\s*[|;]\s*", line)):
            match = label_pattern.match(segment)
            if not match:
                continue
            label = match.group("label").strip()
            field_name = label_lookup.get(_normalise_header(label))
            if not field_name:
                continue
            value = _clean_candidate(field_name, match.group("value"))
            if not value:
                continue
            normalized_line = re.sub(r"\s+", " ", line.casefold()).strip()
            bbox = line_box_lookup.get(normalized_line)
            candidates.append(FieldCandidate(
                field_name, value, line, source.cell,
                _revision_namespace(label, source, document) if field_name == "revision" else None,
                bbox, line_index,
            ))
        normalized_line = re.sub(r"\s+", " ", line.casefold()).strip()
        bbox = line_box_lookup.get(normalized_line)
        existing = {
            (item.field_name, _normalise(item.value))
            for item in candidates if item.line_index == line_index
        }
        for pattern in QUANTITY_PATTERNS:
            for match in pattern.finditer(line):
                value = _clean_candidate("quantity", match.group("value"))
                if value and ("quantity", _normalise(value)) not in existing:
                    candidates.append(FieldCandidate(
                        "quantity", value, line, source.cell, bbox=bbox, line_index=line_index,
                    ))
                    existing.add(("quantity", _normalise(value)))

        for field_name, pattern in NATURAL_LANGUAGE_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            value = _clean_candidate(field_name, match.group("value"))
            if value and (field_name, _normalise(value)) not in existing:
                candidates.append(FieldCandidate(
                    field_name, value, line, source.cell, bbox=bbox, line_index=line_index,
                ))
                existing.add((field_name, _normalise(value)))
    return candidates


def _upsert_part(
    db, rfq: RFQ, part_number: str | None, drawing_number: str | None,
) -> Part | None:
    parts = db.scalars(select(Part).where(
        Part.organisation_id == rfq.organisation_id,
        Part.rfq_id == rfq.id,
    )).all()
    part_matches = [part for part in parts if part_number and _normalise(part.part_number or "") == _normalise(part_number)]
    drawing_matches = [part for part in parts if drawing_number and _normalise(part.drawing_number or "") == _normalise(drawing_number)]
    matches = {part.id: part for part in (*part_matches, *drawing_matches)}
    if len(matches) > 1:
        return None
    part = next(iter(matches.values()), None)
    if not part:
        part = Part(
            organisation_id=rfq.organisation_id,
            rfq_id=rfq.id,
            part_number=part_number,
            drawing_number=drawing_number,
        )
        db.add(part)
        db.flush()
        return part
    if part_number and not part.part_number:
        part.part_number = part_number
    if drawing_number and not part.drawing_number:
        part.drawing_number = drawing_number
    return part


def _evidence_for_candidate(
    db, document: SourceDocument, rfq: RFQ, source: SourceSlice,
    candidate: FieldCandidate, confidence: float,
) -> EvidenceReference:
    evidence = EvidenceReference(
        organisation_id=rfq.organisation_id,
        document_id=document.id,
        page=source.page,
        sheet=source.sheet,
        cell=candidate.cell,
        bbox=candidate.bbox,
        excerpt=candidate.excerpt[:1000],
        method=source.method,
        confidence=confidence,
    )
    db.add(evidence)
    db.flush()
    return evidence


def _record_supersession(
    db, document: SourceDocument, rfq: RFQ, source: SourceSlice, part: Part | None,
) -> None:
    if not part:
        return
    direct_pattern = re.compile(
        r"\b(?:drawing\s+)?(?:revision|rev)\s+([A-Z0-9_-]+(?:\.[A-Z0-9_-]+)*)\s+"
        r"(?:is\s+|was\s+|has been\s+)?superseded\s+by\s+"
        r"(?:drawing\s+)?(?:(?:revision|rev)\s+)?([A-Z0-9_-]+(?:\.[A-Z0-9_-]+)*)",
        re.I,
    )
    pairs = [match.groups() for match in direct_pattern.finditer(source.text)]
    old_matches = list(re.finditer(
        r"\b(?:drawing\s+)?(?:revision|rev)\s+([A-Z0-9_-]+(?:\.[A-Z0-9_-]+)*)\s+"
        r"(?:is\s+|was\s+|has been\s+)?superseded\b",
        source.text,
        re.I,
    ))
    current_matches = list(re.finditer(
        r"\b(?:please\s+)?use\s+(?:the\s+)?(?:current\s+)?drawing\s+"
        r"(?:revision|rev)\s+([A-Z0-9_-]+(?:\.[A-Z0-9_-]+)*)",
        source.text,
        re.I,
    ))
    if len(old_matches) == 1 and len(current_matches) == 1:
        pairs.append((old_matches[0].group(1), current_matches[0].group(1)))
    for old_label, new_label in dict.fromkeys(pairs):
        namespace = "drawing"
        if _normalise(old_label) == _normalise(new_label):
            continue
        exists = db.scalar(select(RevisionSupersession.id).where(
            RevisionSupersession.organisation_id == rfq.organisation_id,
            RevisionSupersession.part_id == part.id,
            RevisionSupersession.revision_namespace == namespace,
            RevisionSupersession.from_revision == old_label,
            RevisionSupersession.to_revision == new_label,
        ))
        if exists:
            continue
        evidence = EvidenceReference(
            organisation_id=rfq.organisation_id,
            document_id=document.id,
            page=source.page,
            sheet=source.sheet,
            cell=source.cell,
            excerpt=source.text[:1000],
            method=source.method,
            confidence=0.98,
        )
        db.add(evidence)
        db.flush()
        db.add(RevisionSupersession(
            organisation_id=rfq.organisation_id,
            rfq_id=rfq.id,
            part_id=part.id,
            revision_namespace=namespace,
            from_revision=old_label,
            to_revision=new_label,
            evidence_id=evidence.id,
        ))
        old_revision = db.scalar(select(PartRevision).where(
            PartRevision.organisation_id == rfq.organisation_id,
            PartRevision.part_id == part.id,
            PartRevision.revision_namespace == namespace,
            PartRevision.revision_label == old_label,
        ))
        if old_revision and old_revision.status != "current":
            old_revision.status = "superseded"
            old_revision.superseded_by_revision = new_label
            old_revision.supersession_evidence_id = evidence.id


def _part_for_source(db, rfq: RFQ, source: SourceSlice) -> Part | None:
    parts = db.scalars(select(Part).where(
        Part.organisation_id == rfq.organisation_id,
        Part.rfq_id == rfq.id,
    )).all()
    text = _normalise(source.text)
    matches = [
        part for part in parts
        if (part.part_number and _normalise(part.part_number) in text)
        or (part.drawing_number and _normalise(part.drawing_number) in text)
    ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        return None
    contextual_numbers = set(re.findall(
        r"\b([A-Z][A-Z0-9]*-\d+(?:-[A-Z0-9]+)*)\s+(?:drawing|part)\b",
        source.text,
        re.I,
    ))
    if len(contextual_numbers) == 1:
        return _upsert_part(db, rfq, next(iter(contextual_numbers)), None)
    return None


def _field_candidates(db, document: SourceDocument, rfq: RFQ, sources: list[SourceSlice]) -> int:
    existing_evidence = select(EvidenceReference.id).where(EvidenceReference.document_id == document.id)
    if db.scalar(select(ExtractedField.id).where(
        ExtractedField.organisation_id == rfq.organisation_id,
        ExtractedField.rfq_id == rfq.id,
        ExtractedField.evidence_id.in_(existing_evidence),
    ).limit(1)):
        return 0

    added = 0
    known_parts = db.scalars(select(Part).where(
        Part.organisation_id == rfq.organisation_id,
        Part.rfq_id == rfq.id,
    )).all()
    for source in sources:
        candidates = _source_candidates(source, document)
        if not candidates:
            _record_supersession(db, document, rfq, source, _part_for_source(db, rfq, source))
            continue
        part_numbers = list(dict.fromkeys(item.value for item in candidates if item.field_name == "part_number"))
        drawing_numbers = list(dict.fromkeys(item.value for item in candidates if item.field_name == "drawing_number"))
        identity_parts: dict[str, Part] = {}
        if len(part_numbers) == 1:
            part = _upsert_part(
                db, rfq, part_numbers[0], drawing_numbers[0] if len(drawing_numbers) == 1 else None
            )
            if part:
                identity_parts[_normalise(part_numbers[0])] = part
        elif part_numbers:
            for value in part_numbers:
                part = _upsert_part(db, rfq, value, None)
                if part:
                    identity_parts[_normalise(value)] = part
        if len(drawing_numbers) == 1 and not identity_parts:
            part = _upsert_part(db, rfq, None, drawing_numbers[0])
            if part:
                identity_parts[f"drawing:{_normalise(drawing_numbers[0])}"] = part
        elif drawing_numbers and not part_numbers:
            for value in drawing_numbers:
                part = _upsert_part(db, rfq, None, value)
                if part:
                    identity_parts[f"drawing:{_normalise(value)}"] = part
        if part_numbers and drawing_numbers:
            for value in drawing_numbers:
                part = _upsert_part(db, rfq, None, value)
                if part:
                    identity_parts[f"drawing:{_normalise(value)}"] = part
        identified_parts = {part.id: part for part in identity_parts.values()}
        source_part = _part_for_source(db, rfq, source)
        source_lines = source.text.splitlines()

        def part_at_line(line_index: int | None) -> Part | None:
            if line_index is None:
                return None
            for prior_line in reversed(source_lines[:line_index + 1]):
                identity_match = re.match(
                    r"\s*(part\s*(?:number|no|#)|drawing\s*(?:number|no|#))\s*[:=]\s*(.+?)\s*$",
                    prior_line,
                    re.I,
                )
                if not identity_match:
                    continue
                identity_value = _normalise(identity_match.group(2))
                if identity_match.group(1).casefold().startswith("drawing"):
                    return identity_parts.get(f"drawing:{identity_value}")
                return identity_parts.get(identity_value)
            return None

        for candidate in candidates:
            part: Part | None = None
            if candidate.field_name == "part_number":
                part = identity_parts.get(_normalise(candidate.value))
            elif candidate.field_name == "drawing_number":
                part = identity_parts.get(f"drawing:{_normalise(candidate.value)}")
                if not part and len(identified_parts) == 1:
                    part = next(iter(identified_parts.values()))
            elif candidate.field_name in RFQ_LEVEL_FIELDS and source.source_type != "spreadsheet":
                excerpt = _normalise(candidate.excerpt)
                explicit_matches = [
                    item for item in identified_parts.values()
                    if (item.part_number and _normalise(item.part_number) in excerpt)
                    or (item.drawing_number and _normalise(item.drawing_number) in excerpt)
                ]
                if len({item.id for item in explicit_matches}) == 1:
                    part = explicit_matches[0]
            elif len(identified_parts) == 1:
                part = next(iter(identified_parts.values()))
            elif source_part is not None:
                part = source_part
            elif len(identified_parts) > 1:
                line = _normalise(candidate.excerpt)
                matching_parts = [
                    identified_parts.get(_normalise(value))
                    for value in (*part_numbers, *drawing_numbers)
                    if _normalise(value) in line
                ]
                matching_parts = [value for value in matching_parts if value]
                if len({value.id for value in matching_parts}) == 1:
                    part = matching_parts[0]
                if not part:
                    part = part_at_line(candidate.line_index)

            if part:
                scope, association = "part", "matched"
            elif candidate.field_name in RFQ_LEVEL_FIELDS and not identified_parts:
                scope, association = "rfq", "rfq_level"
            elif candidate.field_name in RFQ_LEVEL_FIELDS and source.source_type != "spreadsheet":
                scope, association = "rfq", "rfq_level"
            else:
                scope, association = "needs_review", "needs_review"
            confidence = 0.98 if association != "needs_review" else 0.55
            evidence = _evidence_for_candidate(db, document, rfq, source, candidate, confidence)
            revision_context = None
            if candidate.field_name == "revision":
                revision_context = candidate
            else:
                revision_candidates = [
                    item for item in candidates
                    if item.field_name == "revision"
                    and (
                        (source.row_values and item.line_index is None)
                        or (candidate.line_index is not None and item.line_index is not None)
                    )
                ]
                if candidate.line_index is not None:
                    revision_candidates = [
                        item for item in revision_candidates
                        if item.line_index <= candidate.line_index
                        and (part_at_line(item.line_index) == part or part_at_line(item.line_index) is None)
                    ]
                if part is not None:
                    revision_candidates = [
                        item for item in revision_candidates
                        if source.row_values or part_at_line(item.line_index) in {None, part}
                    ]
                drawing_revisions = [
                    item for item in revision_candidates if item.revision_namespace == "drawing"
                ]
                if len(drawing_revisions) == 1:
                    revision_context = drawing_revisions[0]
                elif len(revision_candidates) == 1:
                    revision_context = revision_candidates[0]
            field_record = ExtractedField(
                organisation_id=rfq.organisation_id,
                rfq_id=rfq.id,
                part_id=part.id if part else None,
                field_scope=scope,
                association_status=association,
                field_name=candidate.field_name,
                revision_namespace=revision_context.revision_namespace if revision_context else None,
                revision_label=revision_context.value if revision_context else None,
                raw_value=candidate.value,
                normalised_value=_normalise(candidate.value),
                confidence=confidence,
                evidence_id=evidence.id,
                candidate_group=f"{rfq.id}:{part.id if part else scope}:{candidate.field_name}",
                status="unconfirmed",
            )
            db.add(field_record)
            added += 1
            if part and candidate.field_name == "revision" and candidate.revision_namespace == "drawing":
                revision = db.scalar(select(PartRevision).where(
                    PartRevision.organisation_id == rfq.organisation_id,
                    PartRevision.part_id == part.id,
                    PartRevision.document_id == document.id,
                ))
                if not revision:
                    supersession = next((
                        item for item in db.scalars(select(RevisionSupersession).where(
                            RevisionSupersession.organisation_id == rfq.organisation_id,
                            RevisionSupersession.part_id == part.id,
                            RevisionSupersession.revision_namespace == candidate.revision_namespace,
                        )).all()
                        if _normalise(item.from_revision) == _normalise(candidate.value)
                    ), None)
                    db.add(PartRevision(
                        organisation_id=rfq.organisation_id,
                        rfq_id=rfq.id,
                        part_id=part.id,
                        document_id=document.id,
                        revision_label=candidate.value,
                        revision_namespace=candidate.revision_namespace,
                        status="superseded" if supersession else (
                            "undesignated"
                            if re.search(r"\bDRAWING\s+NO\s*:", source.text, re.I)
                            else "instruction"
                        ),
                        superseded_by_revision=supersession.to_revision if supersession else None,
                        supersession_evidence_id=supersession.evidence_id if supersession else None,
                    ))
        if len(identified_parts) == 1:
            _record_supersession(db, document, rfq, source, next(iter(identified_parts.values())))
        else:
            _record_supersession(db, document, rfq, source, _part_for_source(db, rfq, source))
    return added


def _evaluate_condition(condition: str | None, fields: dict[str, str]) -> bool | None:
    if not condition:
        return True
    match = re.fullmatch(r"\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*(==|!=|contains)\s*['\"]([^'\"]{1,100})['\"]\s*", condition)
    if not match:
        return None
    field, operator, expected = match.groups()
    actual = fields.get(field)
    if actual is None:
        return None
    if operator == "==":
        return _normalise(actual) == _normalise(expected)
    if operator == "!=":
        return _normalise(actual) != _normalise(expected)
    return expected.casefold() in actual.casefold()


def _build_conflicts(db, rfq: RFQ) -> None:
    fields = db.scalars(
        select(ExtractedField).where(
            ExtractedField.organisation_id == rfq.organisation_id,
            ExtractedField.rfq_id == rfq.id,
        )
    ).all()
    parts = {item.id: item for item in db.scalars(select(Part).where(
        Part.organisation_id == rfq.organisation_id,
        Part.rfq_id == rfq.id,
    )).all()}
    superseded = db.scalars(select(RevisionSupersession).where(
        RevisionSupersession.organisation_id == rfq.organisation_id,
        RevisionSupersession.rfq_id == rfq.id,
    )).all()
    superseded_keys = {
        (item.part_id, item.revision_namespace, _normalise(item.from_revision))
        for item in superseded
    }
    revision_records = {
        (item.part_id, item.document_id): item
        for item in db.scalars(select(PartRevision).where(
            PartRevision.organisation_id == rfq.organisation_id,
            PartRevision.rfq_id == rfq.id,
        )).all()
    }
    groups: dict[tuple[str, str | None, str | None, str | None, str | None], list[ExtractedField]] = {}
    for field in fields:
        if (
            not field.raw_value or field.status == "rejected"
            or float(field.confidence or 0) < 0.75
        ):
            continue
        if field.field_scope == "rfq" and field.association_status == "rfq_level":
            scope, part_id = "rfq", None
        elif field.field_scope == "part" and field.association_status == "matched" and field.part_id:
            scope, part_id = "part", field.part_id
        else:
            continue
        if field.field_name == "revision":
            if not field.revision_namespace or field.revision_namespace not in {"drawing", "specification", "part"}:
                continue
            evidence = db.get(EvidenceReference, field.evidence_id) if field.evidence_id else None
            revision_record = revision_records.get((field.part_id, evidence.document_id)) if (
                field.part_id and evidence
            ) else None
            superseded_key = (
                field.part_id,
                field.revision_namespace,
                _normalise(field.raw_value),
            )
            if superseded_key in superseded_keys and not (
                revision_record and revision_record.status == "current"
            ):
                continue
            if revision_record and revision_record.status in {
                "undesignated", "historical", "superseded",
            }:
                continue
            key = (scope, part_id, field.field_name, field.revision_namespace, None)
            groups.setdefault(key, []).append(field)
            continue
        if field.part_id and field.revision_namespace and field.revision_label:
            evidence = db.get(EvidenceReference, field.evidence_id) if field.evidence_id else None
            revision_record = revision_records.get((field.part_id, evidence.document_id)) if (
                evidence
            ) else None
            if (
                (field.part_id, field.revision_namespace, _normalise(field.revision_label)) in superseded_keys
                and not (revision_record and revision_record.status == "current")
            ):
                continue
        key = (scope, part_id, field.field_name, None, None)
        groups.setdefault(key, []).append(field)

    organisation = db.get(Organisation, rfq.organisation_id)
    aliases = (organisation.settings or {}).get("aliases", {}) if organisation else {}

    def normalise_candidate(field_name: str, raw_value: str) -> str:
        normalized = _normalise(raw_value)
        if field_name != "material" or not isinstance(aliases, dict):
            return normalized
        material_aliases = aliases.get("materials", {})
        if isinstance(material_aliases, dict):
            for alias, canonical in material_aliases.items():
                if isinstance(canonical, str) and _normalise(str(alias)) == normalized:
                    return _normalise(canonical)
        return normalized

    computed: dict[tuple[str, str | None, str, str | None, str | None], list[ExtractedField]] = {}
    for (scope, part_id, name, revision_namespace, _), values in groups.items():
        revision_labels = {_normalise(item.revision_label or "") for item in values if item.revision_label}
        if name in REVISION_CONTEXT_FIELDS and len(revision_labels) > 1:
            for label in revision_labels:
                scoped = [item for item in values if _normalise(item.revision_label or "") == label]
                computed[(scope, part_id, name, None, label)] = scoped
            unlabelled = [item for item in values if not item.revision_label]
            if unlabelled:
                for label in revision_labels:
                    computed.setdefault((scope, part_id, name, None, label), []).extend(unlabelled)
        else:
            label = None
            computed[(scope, part_id, name, revision_namespace, label)] = values

    active_keys: set[tuple[str, str | None, str, str | None, str | None]] = set()
    for key, candidates in computed.items():
        scope, part_id, name, revision_namespace, revision_label = key
        distinct: dict[str, str] = {}
        for item in candidates:
            distinct.setdefault(normalise_candidate(name, item.raw_value or ""), item.raw_value or "")
        if len(distinct) < 2:
            continue
        active_keys.add(key)
        candidate_json = []
        for item in candidates:
            evidence = db.get(EvidenceReference, item.evidence_id) if item.evidence_id else None
            doc = db.get(SourceDocument, evidence.document_id) if evidence else None
            part = parts.get(part_id or "")
            candidate_json.append({
                "field_id": item.id,
                "part_id": item.part_id,
                "part_number": part.part_number if part else None,
                "drawing_number": part.drawing_number if part else None,
                "value": item.raw_value,
                "normalised_value": item.normalised_value,
                "revision_namespace": item.revision_namespace,
                "revision_label": item.revision_label,
                "document_id": doc.id if doc else None,
                "document_name": doc.original_filename if doc else None,
                "page": evidence.page if evidence else None,
                "sheet": evidence.sheet if evidence else None,
                "cell": evidence.cell if evidence else None,
                "excerpt": evidence.excerpt if evidence else None,
            })
        existing = db.scalar(select(ConflictFinding).where(
            ConflictFinding.organisation_id == rfq.organisation_id,
            ConflictFinding.rfq_id == rfq.id,
            ConflictFinding.field_scope == scope,
            ConflictFinding.part_id == part_id,
            ConflictFinding.field_name == name,
            ConflictFinding.revision_namespace == revision_namespace,
            ConflictFinding.revision_label == revision_label,
        ))
        if existing:
            previous_values = {
                _normalise(str(item.get("value", "")))
                for item in existing.candidates if isinstance(item, dict)
            }
            current_values = {
                _normalise(str(item.get("value", ""))) for item in candidate_json
            }
            if existing.status == "resolved" and previous_values != current_values:
                before = {"status": existing.status, "chosen_value": existing.chosen_value}
                existing.status = "open"
                existing.chosen_value = None
                existing.reason = "New evidence changed the candidate set; review the conflict again."
                existing.candidates = candidate_json
                existing.version += 1
                db.add(AuditEvent(
                    organisation_id=rfq.organisation_id,
                    action="conflict.reopened",
                    target_type="conflict",
                    target_id=existing.id,
                    reason=existing.reason,
                    before=before,
                    after={"status": "open", "candidate_values": sorted(current_values)},
                ))
            elif existing.status != "resolved":
                existing.candidates = candidate_json
            continue
        db.add(ConflictFinding(
            organisation_id=rfq.organisation_id,
            rfq_id=rfq.id,
            part_id=part_id,
            field_scope=scope,
            field_name=name,
            revision_namespace=revision_namespace,
            revision_label=revision_label,
            candidates=candidate_json,
            severity="critical" if name in {"part_number", "revision", "quantity", "material"} else "warning",
            status="open",
        ))

    old_conflicts = db.scalars(select(ConflictFinding).where(
        ConflictFinding.organisation_id == rfq.organisation_id,
        ConflictFinding.rfq_id == rfq.id,
        ConflictFinding.status.in_(["open", "needs_review"]),
    )).all()
    for conflict in old_conflicts:
        if conflict.field_scope == "needs_review":
            associated = any(
                field.field_name == conflict.field_name
                and field.association_status in {"matched", "rfq_level"}
                and field.raw_value and field.status != "rejected"
                for field in fields
            )
            if associated:
                conflict.status = "not_applicable"
                conflict.reason = "Legacy finding re-evaluated after part-scoped extraction."
            continue
        key = (
            conflict.field_scope, conflict.part_id, conflict.field_name,
            conflict.revision_namespace, _normalise(conflict.revision_label or "") or None,
        )
        if key not in active_keys:
            conflict.status = "not_applicable"
            conflict.reason = "Re-evaluated: candidates no longer conflict in the same part and revision context."


def _evaluate_gaps(db, rfq: RFQ) -> None:
    templates = db.scalars(
        select(ChecklistTemplate).where(
            ChecklistTemplate.organisation_id == rfq.organisation_id,
            ChecklistTemplate.process == rfq.process,
            ChecklistTemplate.enabled.is_(True),
        )
    ).all()
    fields = db.scalars(
        select(ExtractedField).where(
            ExtractedField.organisation_id == rfq.organisation_id,
            ExtractedField.rfq_id == rfq.id,
        )
    ).all()
    parts = db.scalars(select(Part).where(
        Part.organisation_id == rfq.organisation_id,
        Part.rfq_id == rfq.id,
    )).all()
    documents = db.scalars(select(SourceDocument).where(
        SourceDocument.organisation_id == rfq.organisation_id,
        SourceDocument.rfq_id == rfq.id,
    )).all()
    unreadable_documents = [
        document for document in documents
        if document.processing_status in {"failed", "needs_attention"}
    ]
    user_decisions = set(db.scalars(select(ReviewDecision.target_id).where(
        ReviewDecision.organisation_id == rfq.organisation_id,
        ReviewDecision.rfq_id == rfq.id,
        ReviewDecision.target_type == "gaps",
        ReviewDecision.action.in_(["resolve", "not_applicable"]),
    )).all())
    for template in templates:
        items = db.scalars(
            select(ChecklistItem).where(
                ChecklistItem.organisation_id == rfq.organisation_id,
                ChecklistItem.template_id == template.id,
                ChecklistItem.enabled.is_(True),
            )
        ).all()
        for item in items:
            existing_items = db.scalars(select(GapFinding).where(
                GapFinding.organisation_id == rfq.organisation_id,
                GapFinding.rfq_id == rfq.id,
                GapFinding.item_id == item.id,
            )).all()
            if item.requirement == "optional":
                for existing in existing_items:
                    if existing.status in {"open", "needs_review", "found_unconfirmed", "uncertain", "unreadable", "conflicting"}:
                        existing.status = "not_applicable"
                        existing.reason = "Checklist requirement is configured as optional."
                continue
            field_name = (
                _field_for_header(item.field_name) if item.field_name else None
            ) or item.field_name or _field_for_header(item.name) or _normalise_header(item.name)
            rfq_scope = field_name in RFQ_LEVEL_FIELDS
            targets: list[Part | None] = list(parts) if parts and not rfq_scope else [None]
            ambiguous_fields = [
                field for field in fields
                if field.field_name == field_name and field.raw_value
                and field.association_status == "needs_review"
            ]
            for part in targets:
                scope = "rfq" if part is None else "part"
                part_id = part.id if part else None
                existing = db.scalar(select(GapFinding).where(
                    GapFinding.organisation_id == rfq.organisation_id,
                    GapFinding.rfq_id == rfq.id,
                    GapFinding.item_id == item.id,
                    GapFinding.part_id == part_id,
                ))
                candidate_fields = [
                    field for field in fields
                    if field.field_name == field_name and field.raw_value
                    and field.status != "rejected"
                    and (
                        (part is not None and field.part_id == part_id
                         and field.field_scope == "part" and field.association_status == "matched")
                        or (part is None and field.field_scope == "rfq"
                            and field.association_status == "rfq_level")
                        or (part is None and field_name in RFQ_LEVEL_FIELDS
                            and field.field_scope == "part" and field.association_status == "matched")
                    )
                ]
                weak_fields = [
                    field for field in candidate_fields
                    if float(field.confidence or 0) < 0.75
                ]
                valid_fields = [
                    field for field in candidate_fields
                    if float(field.confidence or 0) >= 0.75
                ]
                confirmed_values = {
                    field.field_name: field.raw_value
                    for field in fields
                    if field.raw_value and field.status in {"confirmed", "edited"}
                    and float(field.confidence or 0) >= 0.75
                    and (
                        (part is not None and field.field_scope == "part"
                         and field.association_status == "matched" and field.part_id == part_id)
                        or (field.field_scope == "rfq" and field.association_status == "rfq_level")
                    )
                }
                condition = _evaluate_condition(
                    item.condition,
                    {**confirmed_values, "process": rfq.process},
                )
                if condition is False:
                    if existing:
                        existing.status = "not_applicable"
                        existing.reason = "Configured condition evaluated false against confirmed fields."
                    continue
                if existing and existing.status in {"resolved", "dismissed"} and (
                    existing.id in user_decisions or existing.status == "dismissed"
                ):
                    continue
                if existing and existing.status == "not_applicable" and existing.id in user_decisions:
                    continue
                if existing and existing.status == "not_applicable" and not (
                    (existing.reason or "").startswith("Configured condition evaluated false")
                    or (existing.reason or "").startswith("Checklist requirement is configured as optional")
                ):
                    continue

                evidence_ids = list(dict.fromkeys(
                    field.evidence_id for field in valid_fields + weak_fields + ambiguous_fields
                    if field.evidence_id
                ))
                if condition is None:
                    status = "needs_review"
                    reason = f"Condition for {item.name} could not be evaluated from confirmed fields."
                elif valid_fields:
                    status = "conflicting" if any(
                        conflict.field_name == field_name
                        and conflict.part_id == part_id
                        and conflict.status == "open"
                        for conflict in db.scalars(select(ConflictFinding).where(
                            ConflictFinding.organisation_id == rfq.organisation_id,
                            ConflictFinding.rfq_id == rfq.id,
                        )).all()
                    ) else (
                        "resolved" if all(f.status in {"confirmed", "edited"} for f in valid_fields)
                        else "found_unconfirmed"
                    )
                    reason = "Candidate value found; review the associated extracted field." if status == "found_unconfirmed" else None
                elif weak_fields:
                    status = "uncertain"
                    reason = "A candidate was found, but its extraction confidence is below the confirmation threshold."
                elif ambiguous_fields:
                    status = "needs_review"
                    reason = "A candidate was found but cannot yet be reliably associated with this part."
                elif unreadable_documents:
                    status = "unreadable"
                    reason = "One or more source documents could not be read; absence cannot be confirmed."
                    prior_evidence_ids = set(existing.evidence_ids or []) if existing else set()
                    prior_document_ids = {
                        evidence.document_id
                        for evidence in db.scalars(select(EvidenceReference).where(
                            EvidenceReference.organisation_id == rfq.organisation_id,
                            EvidenceReference.id.in_(prior_evidence_ids),
                            EvidenceReference.method == "processing_status",
                        )).all()
                    } if prior_evidence_ids else set()
                    evidence_ids = [
                        evidence.id
                        for evidence in db.scalars(select(EvidenceReference).where(
                            EvidenceReference.organisation_id == rfq.organisation_id,
                            EvidenceReference.id.in_(prior_evidence_ids),
                            EvidenceReference.method == "processing_status",
                        )).all()
                    ] if prior_evidence_ids else []
                    for document in unreadable_documents:
                        if document.id in prior_document_ids:
                            continue
                        evidence = EvidenceReference(
                            organisation_id=rfq.organisation_id,
                            document_id=document.id,
                            excerpt=document.extraction_warning or f"Document processing status: {document.processing_status}.",
                            method="processing_status",
                            confidence=0.0,
                        )
                        db.add(evidence)
                        db.flush()
                        evidence_ids.append(evidence.id)
                        prior_document_ids.add(document.id)
                else:
                    status = "open"
                    reason = item.explanation or f"{item.requirement.title()} requirement was not found in processed evidence."
                    prior_evidence_ids = set(existing.evidence_ids or []) if existing else set()
                    scan_evidence = db.scalars(select(EvidenceReference).where(
                        EvidenceReference.organisation_id == rfq.organisation_id,
                        EvidenceReference.id.in_(prior_evidence_ids),
                        EvidenceReference.method == "checklist_scan",
                    )).all() if prior_evidence_ids else []
                    prior_document_ids = {evidence.document_id for evidence in scan_evidence}
                    evidence_ids = [evidence.id for evidence in scan_evidence]
                    for document in documents:
                        if document.id in prior_document_ids:
                            continue
                        evidence = EvidenceReference(
                            organisation_id=rfq.organisation_id,
                            document_id=document.id,
                            excerpt=f"No reliable candidate for '{item.name}' was identified in this processed document.",
                            method="checklist_scan",
                            confidence=0.0,
                        )
                        db.add(evidence)
                        db.flush()
                        evidence_ids.append(evidence.id)
                        prior_document_ids.add(document.id)
                resolved_value = next(
                    (field.raw_value for field in valid_fields if field.raw_value), None
                )
                if existing:
                    existing.status = status
                    existing.reason = reason
                    existing.resolved_value = resolved_value
                    existing.evidence_ids = evidence_ids
                    existing.evidence_id = evidence_ids[0] if evidence_ids else None
                    existing.field_scope = scope
                    existing.version += 1
                else:
                    db.add(GapFinding(
                        organisation_id=rfq.organisation_id,
                        rfq_id=rfq.id,
                        item_id=item.id,
                        part_id=part_id,
                        field_scope=scope,
                        name=item.name,
                        requirement=item.requirement,
                        severity=item.severity,
                        status=status,
                        explanation=reason,
                        reason=reason,
                        resolved_value=resolved_value,
                        evidence_ids=evidence_ids,
                        evidence_id=evidence_ids[0] if evidence_ids else None,
                    ))


def _evaluate_flags(db, rfq: RFQ, sources: list[SourceSlice], document: SourceDocument) -> None:
    parts = db.scalars(select(Part).where(
        Part.organisation_id == rfq.organisation_id,
        Part.rfq_id == rfq.id,
    )).all()
    rules = db.scalars(
        select(CostDriverRule).where(
            CostDriverRule.organisation_id == rfq.organisation_id,
            CostDriverRule.enabled.is_(True),
        )
    ).all()
    for rule in rules:
        if rule.process and rule.process != rfq.process:
            continue
        try:
            pattern = re.compile(rule.pattern, re.I)
        except re.error:
            continue
        for source in sources:
            identity_candidates = _source_candidates(source, document)
            part_numbers = {
                _normalise(item.value) for item in identity_candidates if item.field_name == "part_number"
            }
            drawing_numbers = {
                _normalise(item.value) for item in identity_candidates if item.field_name == "drawing_number"
            }
            matched_parts = [
                part for part in parts
                if (part.part_number and _normalise(part.part_number) in part_numbers)
                or (part.drawing_number and _normalise(part.drawing_number) in drawing_numbers)
            ]
            matched_part_ids = {part.id for part in matched_parts}
            source_text = _normalise(source.text)
            source_parts = [
                part for part in parts
                if (part.part_number and _normalise(part.part_number) in source_text)
                or (part.drawing_number and _normalise(part.drawing_number) in source_text)
            ]
            source_part_ids = {part.id for part in source_parts}
            part_id = (
                next(iter(matched_part_ids))
                if len(matched_part_ids) == 1 else
                (next(iter(source_part_ids)) if len(source_part_ids) == 1 else None)
            )
            revisions = [
                item for item in identity_candidates
                if item.field_name == "revision" and item.revision_namespace == "drawing"
            ]
            revision_label = revisions[0].value if len(revisions) == 1 else None
            revision_namespace = revisions[0].revision_namespace if len(revisions) == 1 else None
            for match in pattern.finditer(source.text):
                matched_text = match.group(0).strip()
                excerpt = source.text[max(0, match.start() - 40): min(len(source.text), match.end() + 60)].strip()
                requirement = matched_text
                if rule.category.casefold() == "coating":
                    before_match = source.text[max(0, match.start() - 30):match.start()]
                    coating_prefix = re.search(
                        r"\b(?:zinc|nickel|chrome|electroless\s+nickel)\s+$",
                        before_match,
                        re.I,
                    )
                    if coating_prefix:
                        requirement = f"{coating_prefix.group(0)}{requirement}"
                    after_match = source.text[match.end():match.end() + 40]
                    ral = re.match(r"\s*[,/-]?\s*(RAL\s*\d{4})\b", after_match, re.I)
                    if ral:
                        requirement = f"{requirement} {ral.group(1)}"
                requirement_key = _normalise(requirement)
                existing = db.scalar(select(CostDriverFlag).where(
                    CostDriverFlag.organisation_id == rfq.organisation_id,
                    CostDriverFlag.rfq_id == rfq.id,
                    CostDriverFlag.part_id == part_id,
                    CostDriverFlag.rule_id == rule.id,
                    CostDriverFlag.requirement_key == requirement_key,
                ))
                evidence = db.scalar(select(EvidenceReference).where(
                    EvidenceReference.organisation_id == rfq.organisation_id,
                    EvidenceReference.document_id == document.id,
                    EvidenceReference.excerpt == excerpt[:1000],
                    EvidenceReference.page == source.page,
                    EvidenceReference.sheet == source.sheet,
                    EvidenceReference.cell == source.cell,
                ))
                if not evidence:
                    evidence = EvidenceReference(
                        organisation_id=rfq.organisation_id,
                        document_id=document.id,
                        page=source.page,
                        sheet=source.sheet,
                        cell=source.cell,
                        excerpt=excerpt[:1000],
                        method=source.method,
                        confidence=0.98,
                    )
                    db.add(evidence)
                    db.flush()
                if not existing:
                    existing = CostDriverFlag(
                        organisation_id=rfq.organisation_id,
                        rfq_id=rfq.id,
                        part_id=part_id,
                        rule_id=rule.id,
                        requirement_key=requirement_key,
                        revision_namespace=revision_namespace,
                        revision_label=revision_label,
                        name=rule.name,
                        category=rule.category,
                        severity=rule.severity,
                        explanation=f"Matched configured rule: {rule.name}.",
                        evidence_id=evidence.id,
                        status="needs_review",
                    )
                    db.add(existing)
                    db.flush()
                link_exists = db.scalar(select(CostDriverFlagEvidence.id).where(
                    CostDriverFlagEvidence.organisation_id == rfq.organisation_id,
                    CostDriverFlagEvidence.flag_id == existing.id,
                    CostDriverFlagEvidence.evidence_id == evidence.id,
                ))
                if not link_exists:
                    db.add(CostDriverFlagEvidence(
                        organisation_id=rfq.organisation_id,
                        flag_id=existing.id,
                        evidence_id=evidence.id,
                    ))


def _stage_eml_attachments(db, rfq: RFQ, document: SourceDocument) -> tuple[list[str], list[str]]:
    path = get_settings().storage_path / document.storage_key
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    report = []
    job_ids = []
    warnings = []
    for index, part in enumerate(message.walk(), start=1):
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if not filename and part.get_content_disposition() != "attachment":
            continue
        mime_type = part.get_content_type()
        if not filename:
            extension = mimetypes.guess_extension(mime_type, strict=False) or ".bin"
            filename = f"attachment-{index}{extension}"
        filename = safe_filename(filename)
        try:
            payload = part.get_payload(decode=True)
        except (binascii.Error, ValueError) as exc:
            payload = None
            reason = f"MIME payload could not be decoded ({type(exc).__name__})."
        else:
            defects = [type(defect).__name__ for defect in part.defects]
            reason = (
                "MIME payload contains decoding defects: " + ", ".join(defects) + "."
                if defects else ""
            )
        if not payload:
            reason = reason or "MIME attachment payload is empty or unavailable."
        elif not reason:
            extension = Path(filename).suffix.lower()
            if extension not in ALLOWED_EXTENSIONS or extension == ".eml":
                reason = f"Attachment format {extension or 'unknown'} is not supported."
            else:
                try:
                    stored_name, content, content_type, size = store_content(
                        filename, payload, mime_type,
                    )
                except HTTPException as exc:
                    reason = str(exc.detail)
                else:
                    digest = hashlib.sha256(content).hexdigest()
                    child = db.scalar(select(SourceDocument).where(
                        SourceDocument.organisation_id == rfq.organisation_id,
                        SourceDocument.rfq_id == rfq.id,
                        SourceDocument.sha256 == digest,
                    ))
                    if not child:
                        child = SourceDocument(
                            organisation_id=rfq.organisation_id,
                            rfq_id=rfq.id,
                            original_filename=stored_name,
                            content_type=content_type,
                            size_bytes=size,
                            sha256=digest,
                            storage_key=f"{digest[:2]}/{digest}",
                            processing_status="queued",
                            parent_document_id=document.id,
                        )
                        db.add(child)
                        db.flush()
                    elif not child.parent_document_id:
                        child.parent_document_id = document.id
                    if child.processing_status in {"queued", "failed", "needs_attention"}:
                        existing_job = db.scalar(select(ProcessingJob).where(
                            ProcessingJob.organisation_id == rfq.organisation_id,
                            ProcessingJob.document_id == child.id,
                            ProcessingJob.status.in_(["queued", "processing"]),
                        ))
                        if not existing_job:
                            child_job = ProcessingJob(
                                organisation_id=rfq.organisation_id,
                                rfq_id=rfq.id,
                                document_id=child.id,
                                job_type="ingest",
                                status="queued",
                            )
                            db.add(child_job)
                            db.flush()
                            job_ids.append(child_job.id)
                    report.append({
                        "filename": filename,
                        "mime_type": mime_type,
                        "status": "extracted",
                        "child_document_id": child.id,
                        "reason": None,
                    })
                    continue
        warning = f"Attachment '{filename}' ({mime_type}): {reason}"
        warnings.append(warning)
        report.append({
            "filename": filename,
            "mime_type": mime_type,
            "status": "skipped",
            "child_document_id": None,
            "reason": reason,
        })
    document.attachment_report = report
    return warnings, job_ids


def enqueue(job_id: str) -> None:
    with _active_lock:
        if job_id in _active_jobs:
            return
        _active_jobs.add(job_id)
    _executor.submit(_process_job, job_id)


def _sync_processing_status(db, rfq: RFQ) -> None:
    jobs = db.scalars(select(ProcessingJob).where(
        ProcessingJob.organisation_id == rfq.organisation_id,
        ProcessingJob.rfq_id == rfq.id,
    )).all()
    documents = db.scalars(select(SourceDocument).where(
        SourceDocument.organisation_id == rfq.organisation_id,
        SourceDocument.rfq_id == rfq.id,
    )).all()
    statuses = {job.status for job in jobs}
    if "processing" in statuses:
        rfq.processing_status = "processing"
    elif "queued" in statuses:
        rfq.processing_status = "queued"
    elif "failed" in statuses:
        rfq.processing_status = "failed"
    elif any(document.processing_status == "needs_attention" for document in documents):
        rfq.processing_status = "needs_attention"
    elif jobs and all(job.status == "completed" for job in jobs):
        rfq.processing_status = "completed"
    else:
        rfq.processing_status = "queued"


def _process_job(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.get(ProcessingJob, job_id)
        if not job:
            return
        rfq_id = job.rfq_id
    finally:
        db.close()
    with _active_lock:
        rfq_lock = _rfq_processing_locks.setdefault(rfq_id, threading.Lock())
    with rfq_lock:
        _process_job_locked(job_id)


def _process_job_locked(job_id: str) -> None:
    db = SessionLocal()
    job = None
    attachment_job_ids = []
    try:
        job = db.get(ProcessingJob, job_id)
        if not job or job.status == "completed":
            return
        job.status = "processing"
        job.attempts += 1
        rfq = db.scalar(select(RFQ).where(RFQ.id == job.rfq_id, RFQ.organisation_id == job.organisation_id))
        document = db.scalar(
            select(SourceDocument).where(
                SourceDocument.id == job.document_id,
                SourceDocument.organisation_id == job.organisation_id,
            )
        ) if job.document_id else None
        if not rfq or not document:
            raise ValueError("Processing record was not found in the tenant scope.")
        rfq.processing_status = "processing"
        document.processing_status = "processing"
        job.error = None
        _sync_processing_status(db, rfq)
        db.commit()
        sources = _read_sources(document)
        attachment_warnings = []
        if Path(document.original_filename).suffix.lower() == ".eml":
            attachment_warnings, attachment_job_ids = _stage_eml_attachments(db, rfq, document)
        for source in sources:
            if source.page is not None:
                db.add(
                    DocumentPage(
                        organisation_id=rfq.organisation_id,
                        document_id=document.id,
                        page_number=source.page,
                        text=source.text,
                        method=source.method,
                        warning="No embedded text found; OCR is disabled." if not source.text.strip() else None,
                    )
                )
        added = _field_candidates(db, document, rfq, sources)
        _evaluate_flags(db, rfq, sources, document)
        if not any(source.text.strip() for source in sources):
            document.processing_status = "needs_attention"
            warning = "No readable text was extracted. OCR is disabled; manual review is required."
            document.extraction_warning = " ".join([warning, *attachment_warnings])
        elif attachment_warnings:
            document.processing_status = "needs_attention"
            document.extraction_warning = " ".join(attachment_warnings)
        else:
            document.processing_status = "completed"
            document.extraction_warning = None
        if document.parent_document_id:
            parent = db.scalar(select(SourceDocument).where(
                SourceDocument.organisation_id == rfq.organisation_id,
                SourceDocument.rfq_id == rfq.id,
                SourceDocument.id == document.parent_document_id,
            ))
            if parent:
                parent.attachment_report = [
                    {
                        **attachment,
                        "status": document.processing_status,
                        "reason": document.extraction_warning,
                    }
                    if attachment.get("child_document_id") == document.id else attachment
                    for attachment in parent.attachment_report
                ]
                if document.processing_status == "needs_attention":
                    warning = (
                        f"Attachment '{document.original_filename}' ({document.content_type}): "
                        f"{document.extraction_warning or 'manual review is required.'}"
                    )
                    parent.extraction_warning = " ".join(
                        item for item in (parent.extraction_warning, warning) if item
                    )
                    parent.processing_status = "needs_attention"
        _sync_processing_status(db, rfq)
        _build_conflicts(db, rfq)
        _evaluate_gaps(db, rfq)
        if added or sources:
            if rfq.lifecycle_status == "draft":
                rfq.lifecycle_status = "review_required"
        job.status = "completed"
        _sync_processing_status(db, rfq)
        db.add(
            Notification(
                organisation_id=rfq.organisation_id,
                user_id=rfq.owner_id,
                title=(
                    "Document processing completed with warnings"
                    if document.processing_status == "needs_attention"
                    else "Document processing completed"
                ),
                message=(
                    f"{document.original_filename}: {document.processing_status}. "
                    f"{document.extraction_warning or ''}"
                ).strip(),
            )
        )
        db.commit()
        for attachment_job_id in attachment_job_ids:
            enqueue(attachment_job_id)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(f"Processing failed for job {job_id}: {str(exc)}")
        db.rollback()
        if job is not None:
            job = db.get(ProcessingJob, job_id)
            if job:
                job.status = "failed"
                job.error = str(exc)[:1000]
                if job.document_id:
                    document = db.get(SourceDocument, job.document_id)
                    if document:
                        document.processing_status = "failed"
                        if document.parent_document_id:
                            parent = db.scalar(select(SourceDocument).where(
                                SourceDocument.organisation_id == job.organisation_id,
                                SourceDocument.rfq_id == job.rfq_id,
                                SourceDocument.id == document.parent_document_id,
                            ))
                            if parent:
                                failure = (
                                    f"Attachment '{document.original_filename}' ({document.content_type}): "
                                    f"processing failed: {job.error}."
                                )
                                parent.extraction_warning = " ".join(
                                    item for item in (parent.extraction_warning, failure) if item
                                )
                                parent.processing_status = "needs_attention"
                                parent.attachment_report = [
                                    {
                                        **attachment,
                                        "status": "failed",
                                        "reason": f"Processing failed: {job.error}",
                                    }
                                    if attachment.get("child_document_id") == document.id else attachment
                                    for attachment in parent.attachment_report
                                ]
                rfq = db.get(RFQ, job.rfq_id)
                if rfq:
                    _sync_processing_status(db, rfq)
                    db.add(
                        Notification(
                            organisation_id=rfq.organisation_id,
                            user_id=rfq.owner_id,
                            title="Document processing failed",
                            message=f"Job {job.id} failed: {job.error}. Review the job details and retry.",
                        )
                    )
                    db.add(AuditEvent(
                        organisation_id=rfq.organisation_id,
                        action="processing.failed",
                        target_type="processing_job",
                        target_id=job.id,
                        reason=job.error,
                    ))
                db.commit()
    finally:
        db.close()
        with _active_lock:
            _active_jobs.discard(job_id)
