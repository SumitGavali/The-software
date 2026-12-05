from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ChecklistItem, ChecklistTemplate, CostDriverRule


DEFAULT_RULES = [
    ("Material certificate", "certificate", r"\bmaterial certificate\b|\bmill cert\b", "warning"),
    ("Inspection or FAI", "inspection", r"\bFAI\b|\bfirst article\b|\binspection report\b", "warning"),
    ("Special coating or plating", "coating", r"\bpowder coat\b|\banodiz(?:e|ing)\b|\bplating\b", "warning"),
    ("Special packing", "packing", r"\bexport packing\b|\bspecial packing\b|\breturnable packaging\b", "info"),
    ("Tight tolerance", "tolerance", r"\b(?:tolerance|tol)\s*[:=]\s*[±+\-]?\s*0\.0[0-9]", "warning"),
    ("Quantity break", "quantity_break", r"\b(?:qty|quantity)\s*[:=]\s*\d+\s*(?:\/|,)\s*\d+", "info"),
    ("Outside processing", "outside_processing", r"\boutside processing\b|\bsubcontract(?:ed|ing)?\b", "warning"),
    ("Delivery constraint", "delivery", r"\bexpedite\b|\bfirm delivery\b|\bship by\b", "warning"),
]

DEFAULT_FIELDS = [
    ("part_number", "Part number"),
    ("quantity", "Quantity"),
    ("material", "Material and grade"),
    ("thickness", "Thickness"),
    ("finish", "Finish"),
    ("delivery", "Required delivery"),
]


def install_defaults(db: Session, organisation_id: str) -> None:
    for process in ("sheet_metal", "machining", "turning", "enclosure"):
        template = db.scalar(select(ChecklistTemplate).where(
            ChecklistTemplate.organisation_id == organisation_id,
            ChecklistTemplate.process == process,
            ChecklistTemplate.name == f"Standard {process.replace('_', ' ').title()} Checklist",
        ))
        if not template:
            template = ChecklistTemplate(
                organisation_id=organisation_id,
                name=f"Standard {process.replace('_', ' ').title()} Checklist",
                process=process,
            )
            db.add(template)
            db.flush()
        has_items = db.scalar(select(ChecklistItem.id).where(ChecklistItem.template_id == template.id).limit(1))
        if not has_items:
            for field_name, label in DEFAULT_FIELDS:
                db.add(ChecklistItem(
                    organisation_id=organisation_id,
                    template_id=template.id,
                    name=label,
                    field_name=field_name,
                    requirement="required",
                    severity="critical" if field_name in {"part_number", "quantity"} else "warning",
                    explanation=f"Confirm {label.lower()} from customer-provided source evidence.",
                ))
    for name, category, pattern, severity in DEFAULT_RULES:
        exists = db.scalar(select(CostDriverRule.id).where(
            CostDriverRule.organisation_id == organisation_id,
            CostDriverRule.name == name,
        ).limit(1))
        if not exists:
            db.add(CostDriverRule(
                organisation_id=organisation_id, name=name, category=category,
                pattern=pattern, severity=severity, enabled=True,
            ))
