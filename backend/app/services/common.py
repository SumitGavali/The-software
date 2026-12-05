from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent
from app.security import Principal


def audit(
    db: Session,
    principal: Principal,
    action: str,
    target_type: str,
    target_id: str | None,
    before: dict | None = None,
    after: dict | None = None,
    reason: str | None = None,
) -> AuditEvent:
    event = AuditEvent(
        organisation_id=principal.organisation_id,
        actor_id=principal.user.id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        before=before,
        after=after,
        reason=reason,
    )
    db.add(event)
    return event


def tenant_record(db: Session, model, record_id: str, organisation_id: str):
    result = db.scalar(
        select(model).where(model.id == record_id, model.organisation_id == organisation_id)
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Record not found.")
    return result


def pagination(page: int, page_size: int):
    if page < 1 or page_size < 1 or page_size > 200:
        raise HTTPException(status_code=422, detail="page must be positive and page_size must be 1–200.")
    return (page - 1) * page_size
