import csv
import hashlib
import io
import json
import re
import secrets
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

import pymupdf as fitz
from google.auth.exceptions import TransportError as GoogleTransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, inspect, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import Base, get_db
from app.models import (
    AuditEvent,
    ChecklistItem,
    ChecklistTemplate,
    ClarificationDraft,
    ConflictFinding,
    CostDriverFlag,
    CostDriverFlagEvidence,
    CostDriverRule,
    Customer,
    DocumentPage,
    EvidenceReference,
    ExportJob,
    ExtractedField,
    GapFinding,
    HistoricalQuote,
    Invitation,
    Membership,
    Notification,
    Organisation,
    Part,
    ProcessingJob,
    QuoteImportBatch,
    RFQ,
    RevisionComparison,
    PartRevision,
    RevisionChangeItem,
    SimilarityMatch,
    SourceDocument,
    User,
    new_id,
)
from app.schemas import (
    ChecklistCreate,
    ChecklistItemCreate,
    AcceptInvitation,
    CustomerCreate,
    CustomerUpdate,
    DecisionRequest,
    ExportCreate,
    GoogleAuthRequest,
    LoginRequest,
    NotApplicableRequest,
    OrganisationUpdate,
    OrganisationRegister,
    QuoteImportConfirm,
    RFQCreate,
    RFQUpdate,
    RevisionCompareRequest,
    RevisionDesignationRequest,
    RoleUpdate,
    RuleCreate,
    UserInvitation,
)
from app.security import (
    MANAGER_ROLES,
    VALID_ROLES,
    WRITE_ROLES,
    Principal,
    get_principal,
    hash_password,
    issue_token,
    require_roles,
    verify_password,
)
from app.services.common import audit, pagination, tenant_record
from app.services.defaults import install_defaults
from app.services.pipeline import enqueue
from app.services.readiness import readiness
from app.services.storage import safe_filename, store_upload

router = APIRouter()


def _page(items, total: int, page: int, page_size: int):
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _customer(customer: Customer):
    return {
        "id": customer.id,
        "name": customer.name,
        "code": customer.code,
        "email": customer.email,
        "phone": customer.phone,
        "updated_at": customer.updated_at,
    }


def _user(db: Session, user_id: str | None, org_id: str):
    if not user_id:
        return None
    user = db.scalar(
        select(User).join(Membership, Membership.user_id == User.id).where(
            User.id == user_id, Membership.organisation_id == org_id
        )
    )
    return {"id": user.id, "email": user.email, "full_name": user.full_name} if user else None


def _rfq(db: Session, item: RFQ):
    customer = db.get(Customer, item.customer_id)
    return {
        "id": item.id,
        "reference": item.customer_rfq_reference,
        "rfq_reference": item.customer_rfq_reference,
        "customer_rfq_reference": item.customer_rfq_reference,
        "customer_reference": item.customer_rfq_reference,
        "customer": _customer(customer) if customer else None,
        "customer_name": customer.name if customer else None,
        "process": item.process,
        "priority": item.priority,
        "owner": _user(db, item.owner_id, item.organisation_id),
        "owner_name": (_user(db, item.owner_id, item.organisation_id) or {}).get("full_name"),
        "received_at": item.received_date,
        "received_date": item.received_date,
        "due_at": item.due_date,
        "due_date": item.due_date,
        "status": item.lifecycle_status,
        "lifecycle_status": item.lifecycle_status,
        "processing_status": item.processing_status,
        "parts_count": db.scalar(select(func.count(Part.id)).where(Part.rfq_id == item.id)) or 0,
        "updated_at": item.updated_at,
        "notes": item.notes,
        "version": item.version,
    }


def _evidence(db: Session, evidence_id: str | None):
    if not evidence_id:
        return None
    item = db.get(EvidenceReference, evidence_id)
    if not item:
        return None
    document = db.get(SourceDocument, item.document_id)
    return {
        "document_id": item.document_id,
        "document_name": document.original_filename if document else None,
        "page": item.page,
        "sheet": item.sheet,
        "cell": item.cell,
        "region": item.bbox,
        "excerpt": item.excerpt,
        "method": item.method,
        "confidence": float(item.confidence) if item.confidence is not None else None,
    }


def _finding(db: Session, item, kind: str):
    if kind == "field":
        part = db.get(Part, item.part_id) if item.part_id else None
        return {
            "id": item.id,
            "field_name": item.field_name,
            "name": item.field_name.replace("_", " ").title(),
            "part_number": part.part_number if part else None,
            "drawing_number": part.drawing_number if part else None,
            "field_scope": item.field_scope,
            "association_status": item.association_status,
            "revision_namespace": item.revision_namespace,
            "revision_label": item.revision_label,
            "value": item.raw_value,
            "normalised_value": item.normalised_value,
            "confidence": float(item.confidence) if item.confidence is not None else None,
            "status": item.status,
            "reason": item.review_reason,
            "evidence": _evidence(db, item.evidence_id),
            "candidates": [{
                "value": item.raw_value,
                "confidence": float(item.confidence) if item.confidence is not None else None,
                "evidence": _evidence(db, item.evidence_id),
            }],
            "version": item.version,
        }
    if kind == "gap":
        part = db.get(Part, item.part_id) if item.part_id else None
        status = {"open": "missing", "conflicting": "conflicted"}.get(item.status, item.status)
        return {
            "id": item.id, "name": item.name, "field_name": item.name, "requirement": item.requirement,
            "category": "checklist", "severity": item.severity, "status": status,
            "explanation": item.explanation, "reason": item.reason, "value": item.resolved_value,
            "resolved_value": item.resolved_value,
            "chosen_value": item.resolved_value, "part_number": part.part_number if part else None,
            "field_scope": item.field_scope,
            "evidence": _evidence(db, item.evidence_id),
            "evidences": [_evidence(db, evidence_id) for evidence_id in item.evidence_ids],
            "version": item.version,
        }
    if kind == "conflict":
        candidates = []
        for candidate in item.candidates:
            evidence = {
                key: candidate.get(key)
                for key in ("document_id", "document_name", "page", "sheet", "cell", "excerpt")
            }
            candidates.append({**candidate, "evidence": evidence})
        part = db.get(Part, item.part_id) if item.part_id else None
        return {
            "id": item.id, "name": item.field_name.replace("_", " ").title(), "field_name": item.field_name,
            "part_number": part.part_number if part else None,
            "drawing_number": part.drawing_number if part else None,
            "field_scope": item.field_scope,
            "revision_namespace": item.revision_namespace,
            "revision_label": item.revision_label,
            "severity": item.severity, "status": item.status, "candidates": candidates,
            "chosen_value": item.chosen_value, "value": item.chosen_value, "reason": item.reason,
            "version": item.version,
        }
    part = db.get(Part, item.part_id) if item.part_id else None
    evidence_links = db.scalars(select(CostDriverFlagEvidence).where(
        CostDriverFlagEvidence.organisation_id == item.organisation_id,
        CostDriverFlagEvidence.flag_id == item.id,
    )).all()
    evidence_ids = list(dict.fromkeys(
        [item.evidence_id] + [link.evidence_id for link in evidence_links]
    ))
    return {
        "id": item.id, "name": item.name, "field_name": item.name, "category": item.category,
        "severity": item.severity, "status": item.status, "explanation": item.explanation,
        "reason": item.caveat, "evidence": _evidence(db, item.evidence_id),
        "evidences": [_evidence(db, evidence_id) for evidence_id in evidence_ids if evidence_id],
        "part_number": part.part_number if part else None,
        "drawing_number": part.drawing_number if part else None,
        "requirement_key": item.requirement_key,
        "revision_label": item.revision_label,
        "version": item.version,
    }


def _audit_rows(events, db: Session):
    result = []
    for event in events:
        user = db.get(User, event.actor_id) if event.actor_id else None
        result.append({
            "id": event.id,
            "actor": user.full_name if user else "System",
            "actor_id": event.actor_id,
            "action": event.action,
            "target": f"{event.target_type}:{event.target_id}" if event.target_id else event.target_type,
            "target_type": event.target_type,
            "target_id": event.target_id,
            "reason": event.reason,
            "before": event.before,
            "after": event.after,
            "created_at": event.created_at,
        })
    return result


@router.post("/auth/login")
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    membership = db.scalar(select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at))
    if not membership:
        raise HTTPException(status_code=403, detail="No organisation membership is assigned.")
    return {"access_token": issue_token(user.id, user.token_version, membership.organisation_id), "token_type": "bearer"}


@router.post("/auth/register", status_code=201)
def register_organisation(body: OrganisationRegister, db: Session = Depends(get_db)):
    if db.scalar(select(User.id).where(func.lower(User.email) == body.email.lower())):
        raise HTTPException(status_code=409, detail="An account already uses this email.")
    organisation = Organisation(name=body.organisation_name.strip())
    user = User(email=body.email.lower(), full_name=body.full_name.strip(), password_hash=hash_password(body.password))
    db.add_all([organisation, user])
    db.flush()
    membership = Membership(organisation_id=organisation.id, user_id=user.id, role="org_admin")
    db.add(membership)
    install_defaults(db, organisation.id)
    db.add(AuditEvent(
        organisation_id=organisation.id,
        actor_id=user.id,
        action="organisation.created",
        target_type="organisation",
        target_id=organisation.id,
        after={"name": organisation.name},
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account already uses this email.")
    return {
        "access_token": issue_token(user.id, user.token_version, organisation.id),
        "token_type": "bearer",
    }


@router.post("/auth/google")
def google_auth(body: GoogleAuthRequest, db: Session = Depends(get_db)):
    client_id = get_settings().google_client_id
    if not client_id:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured.")
    try:
        claims = id_token.verify_oauth2_token(body.credential, google_requests.Request(), client_id)
    except ValueError:
        raise HTTPException(status_code=401, detail="Google credential is invalid or expired.")
    except GoogleTransportError:
        raise HTTPException(status_code=503, detail="Google sign-in could not be verified right now.")
    email = claims.get("email")
    subject = claims.get("sub")
    if not isinstance(email, str) or claims.get("email_verified") is not True or not isinstance(subject, str):
        raise HTTPException(status_code=401, detail="Google must provide a verified email address.")

    user = db.scalar(select(User).where(func.lower(User.email) == email.lower()))
    if user:
        if not user.is_active or (user.google_subject and user.google_subject != subject):
            raise HTTPException(status_code=403, detail="This Google account cannot access the existing account.")
        membership = db.scalar(select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at))
        if not membership:
            raise HTTPException(status_code=403, detail="No organisation membership is assigned.")
        user.google_subject = subject
        organisation_id = membership.organisation_id
    else:
        organisation_name = (body.organisation_name or "").strip()
        if len(organisation_name) < 2:
            raise HTTPException(status_code=422, detail="Organisation name is required when creating an account with Google.")
        organisation = Organisation(name=organisation_name)
        user = User(
            email=email.lower(),
            full_name=str(claims.get("name") or email.split("@", 1)[0])[:200],
            password_hash=hash_password(secrets.token_urlsafe(48)),
            google_subject=subject,
        )
        db.add_all([organisation, user])
        db.flush()
        db.add(Membership(organisation_id=organisation.id, user_id=user.id, role="org_admin"))
        install_defaults(db, organisation.id)
        db.add(AuditEvent(
            organisation_id=organisation.id,
            actor_id=user.id,
            action="organisation.created",
            target_type="organisation",
            target_id=organisation.id,
            after={"name": organisation.name, "signup_method": "google"},
        ))
        organisation_id = organisation.id
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This Google account was just registered. Please try signing in again.")
    return {"access_token": issue_token(user.id, user.token_version, organisation_id), "token_type": "bearer"}


@router.post("/auth/logout", status_code=204)
def logout(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    principal.user.token_version += 1
    db.commit()
    return Response(status_code=204)


@router.post("/auth/refresh")
def refresh(principal: Principal = Depends(get_principal)):
    return {"access_token": issue_token(principal.user.id, principal.user.token_version, principal.organisation_id), "token_type": "bearer"}


@router.get("/auth/organisations")
def auth_organisations(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rows = db.execute(
        select(Organisation, Membership.role)
        .join(Membership, Membership.organisation_id == Organisation.id)
        .where(Membership.user_id == principal.user.id)
        .order_by(Organisation.name)
    ).all()
    return [{"id": org.id, "name": org.name, "role": role} for org, role in rows]


@router.post("/auth/select-organisation")
def select_organisation(
    body: dict, db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    organisation_id = body.get("organisation_id")
    if not isinstance(organisation_id, str):
        raise HTTPException(status_code=422, detail="organisation_id is required.")
    membership = db.scalar(select(Membership).where(
        Membership.organisation_id == organisation_id,
        Membership.user_id == principal.user.id,
    ))
    if not membership:
        raise HTTPException(status_code=403, detail="You are not a member of that organisation.")
    return {
        "access_token": issue_token(principal.user.id, principal.user.token_version, organisation_id),
        "token_type": "bearer",
    }


@router.get("/auth/me")
def me(principal: Principal = Depends(get_principal)):
    return {
        "id": principal.user.id,
        "email": principal.user.email,
        "name": principal.user.full_name,
        "full_name": principal.user.full_name,
        "role": principal.role,
        "organisation": {"id": principal.organisation.id, "name": principal.organisation.name},
        "organisation_name": principal.organisation.name,
    }


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/health/ready")
def health_ready(db: Session = Depends(get_db)):
    try:
        existing_tables = set(inspect(db.get_bind()).get_table_names())
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Database is not ready.")
    if set(Base.metadata.tables).difference(existing_tables):
        raise HTTPException(status_code=503, detail="Database schema is not migrated.")
    return {"status": "ready", "database": "connected"}


@router.get("/version")
def version():
    return {"name": "rfq-intelligence-desk", "version": "0.1.0"}


@router.get("/dashboard/summary")
def dashboard_summary(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    org_id = principal.organisation_id
    counts = {
        "needing_review": db.scalar(select(func.count(RFQ.id)).where(
            RFQ.organisation_id == org_id, RFQ.lifecycle_status.in_(["review_required", "in_review"])
        )) or 0,
        "blocked": db.scalar(select(func.count(RFQ.id)).where(
            RFQ.organisation_id == org_id, RFQ.lifecycle_status == "blocked"
        )) or 0,
        "ready_for_quotation": db.scalar(select(func.count(RFQ.id)).where(
            RFQ.organisation_id == org_id, RFQ.lifecycle_status == "ready_for_quotation"
        )) or 0,
        "failed_jobs": db.scalar(select(func.count(ProcessingJob.id)).where(
            ProcessingJob.organisation_id == org_id, ProcessingJob.status == "failed"
        )) or 0,
        "assigned_to_me": db.scalar(select(func.count(RFQ.id)).where(
            RFQ.organisation_id == org_id, RFQ.owner_id == principal.user.id,
            RFQ.lifecycle_status.not_in(["archived", "ready_for_quotation"]),
        )) or 0,
    }
    events = db.scalars(
        select(AuditEvent).where(AuditEvent.organisation_id == org_id)
        .order_by(AuditEvent.created_at.desc()).limit(8)
    ).all()
    counts["recent_activity"] = _audit_rows(events, db)
    return counts


@router.get("/customers")
def list_customers(
    search: str = "", page: int = 1, page_size: int = 20,
    db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    offset = pagination(page, page_size)
    stmt = select(Customer).where(Customer.organisation_id == principal.organisation_id)
    if search:
        stmt = stmt.where(or_(Customer.name.ilike(f"%{search}%"), Customer.code.ilike(f"%{search}%")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Customer.name).offset(offset).limit(page_size)).all()
    return _page([_customer(row) for row in rows], total, page, page_size)


@router.post("/customers", status_code=201)
def create_customer(
    body: CustomerCreate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    customer = Customer(organisation_id=principal.organisation_id, **body.model_dump())
    db.add(customer)
    audit(db, principal, "customer.created", "customer", customer.id, after={"name": customer.name})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A customer with this name already exists.")
    db.refresh(customer)
    return _customer(customer)


@router.get("/customers/{customer_id}")
def get_customer(customer_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    customer = tenant_record(db, Customer, customer_id, principal.organisation_id)
    return _customer(customer)


@router.patch("/customers/{customer_id}")
def update_customer(
    customer_id: str, body: CustomerUpdate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    customer = tenant_record(db, Customer, customer_id, principal.organisation_id)
    before = {"name": customer.name, "code": customer.code, "email": customer.email, "phone": customer.phone}
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(customer, key, value)
    audit(db, principal, "customer.updated", "customer", customer.id, before=before, after=body.model_dump(exclude_unset=True))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A customer with this name already exists.")
    db.refresh(customer)
    return _customer(customer)


@router.delete("/customers/{customer_id}", status_code=204)
def delete_customer(
    customer_id: str, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    customer = tenant_record(db, Customer, customer_id, principal.organisation_id)
    if db.scalar(select(RFQ.id).where(RFQ.customer_id == customer.id).limit(1)):
        raise HTTPException(status_code=409, detail="Customer has RFQs and cannot be deleted.")
    audit(db, principal, "customer.deleted", "customer", customer.id, before={"name": customer.name})
    db.delete(customer)
    db.commit()
    return Response(status_code=204)


@router.get("/rfqs")
def list_rfqs(
    search: str = "", status: str | None = None, process: str | None = None,
    customer_id: str | None = None, assigned_to_me: str | None = None,
    page: int = 1, page_size: int = 20, sort: str = "updated_at", direction: str = "desc",
    db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    offset = pagination(page, page_size)
    allowed_sort = {
        "reference": RFQ.customer_rfq_reference, "customer": RFQ.customer_id, "process": RFQ.process,
        "received_at": RFQ.received_date, "due_at": RFQ.due_date, "owner": RFQ.owner_id,
        "status": RFQ.lifecycle_status, "processing_status": RFQ.processing_status,
        "updated_at": RFQ.updated_at,
    }
    if sort not in allowed_sort or direction not in {"asc", "desc"}:
        raise HTTPException(status_code=422, detail="Invalid sort field or direction.")
    stmt = select(RFQ).join(Customer, Customer.id == RFQ.customer_id).where(
        RFQ.organisation_id == principal.organisation_id
    )
    if status:
        stmt = stmt.where(RFQ.lifecycle_status == status)
    if process:
        stmt = stmt.where(RFQ.process == process)
    if customer_id:
        stmt = stmt.where(RFQ.customer_id == customer_id)
    if assigned_to_me:
        stmt = stmt.where(RFQ.owner_id == principal.user.id)
    if search:
        stmt = stmt.where(or_(
            RFQ.customer_rfq_reference.ilike(f"%{search}%"),
            Customer.name.ilike(f"%{search}%"),
        ))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order_column = allowed_sort[sort].desc() if direction == "desc" else allowed_sort[sort].asc()
    rows = db.scalars(stmt.order_by(order_column, RFQ.id).offset(offset).limit(page_size)).all()
    return _page([_rfq(db, row) for row in rows], total, page, page_size)


def _validate_owner(db: Session, org_id: str, owner_id: str | None):
    if owner_id and not db.scalar(
        select(Membership.id).where(Membership.organisation_id == org_id, Membership.user_id == owner_id)
    ):
        raise HTTPException(status_code=422, detail="Owner must be a member of this organisation.")


@router.post("/rfqs", status_code=201)
def create_rfq(
    body: RFQCreate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    customer = tenant_record(db, Customer, body.customer_id, principal.organisation_id)
    _validate_owner(db, principal.organisation_id, body.owner_id)
    rfq = RFQ(
        organisation_id=principal.organisation_id,
        customer_id=customer.id,
        customer_rfq_reference=body.customer_rfq_reference,
        received_date=body.received_date.isoformat(),
        due_date=body.due_date.isoformat() if body.due_date else None,
        process=body.process,
        priority=body.priority,
        owner_id=body.owner_id,
        notes=body.notes,
    )
    db.add(rfq)
    db.flush()
    audit(db, principal, "rfq.created", "rfq", rfq.id, after={"customer_rfq_reference": rfq.customer_rfq_reference})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An RFQ with this customer reference already exists.")
    db.refresh(rfq)
    return _rfq(db, rfq)


@router.get("/rfqs/{rfq_id}")
def get_rfq(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    return _rfq(db, tenant_record(db, RFQ, rfq_id, principal.organisation_id))


@router.patch("/rfqs/{rfq_id}")
def update_rfq(
    rfq_id: str, body: RFQUpdate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    if body.customer_id:
        tenant_record(db, Customer, body.customer_id, principal.organisation_id)
    _validate_owner(db, principal.organisation_id, body.owner_id)
    if body.due_date and body.received_date and body.due_date < body.received_date:
        raise HTTPException(status_code=422, detail="Due date cannot be before received date.")
    before = {"lifecycle_status": rfq.lifecycle_status, "process": rfq.process, "due_date": rfq.due_date, "version": rfq.version}
    for key, value in body.model_dump(exclude_unset=True).items():
        if key in {"received_date", "due_date"}:
            value = value.isoformat() if value else None
        setattr(rfq, key, value)
    rfq.version += 1
    audit(db, principal, "rfq.updated", "rfq", rfq.id, before=before, after=body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(rfq)
    return _rfq(db, rfq)


@router.get("/rfqs/{rfq_id}/readiness")
def get_readiness(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    return readiness(db, rfq)


@router.post("/rfqs/{rfq_id}/ready")
def mark_ready(
    rfq_id: str, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    result = readiness(db, rfq)
    if not result["is_ready"]:
        raise HTTPException(status_code=409, detail="RFQ is not ready: " + "; ".join(result["blockers"]))
    before = rfq.lifecycle_status
    rfq.lifecycle_status = "ready_for_quotation"
    rfq.version += 1
    audit(db, principal, "rfq.marked_ready", "rfq", rfq.id, before={"status": before}, after={"status": rfq.lifecycle_status})
    db.commit()
    return {**readiness(db, rfq), "rfq": _rfq(db, rfq)}


@router.post("/rfqs/{rfq_id}/archive")
def archive_rfq(
    rfq_id: str, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    before = rfq.lifecycle_status
    rfq.lifecycle_status = "archived"
    audit(db, principal, "rfq.archived", "rfq", rfq.id, before={"status": before}, after={"status": "archived"})
    db.commit()
    return _rfq(db, rfq)


@router.post("/rfqs/{rfq_id}/documents", status_code=201)
async def upload_documents(
    rfq_id: str,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    if not files:
        raise HTTPException(status_code=422, detail="Choose at least one file.")
    created = []
    for upload in files:
        filename, _content, content_type, size = await store_upload(upload)
        digest = __import__("hashlib").sha256(_content).hexdigest()
        existing = db.scalar(
            select(SourceDocument).where(
                SourceDocument.organisation_id == principal.organisation_id,
                SourceDocument.rfq_id == rfq.id,
                SourceDocument.sha256 == digest,
            )
        )
        if existing:
            created.append(existing)
            continue
        document = SourceDocument(
            organisation_id=principal.organisation_id,
            rfq_id=rfq.id,
            original_filename=filename,
            content_type=content_type,
            size_bytes=size,
            sha256=digest,
            storage_key=f"{digest[:2]}/{digest}",
            processing_status="queued",
        )
        job = ProcessingJob(
            organisation_id=principal.organisation_id,
            rfq_id=rfq.id,
            job_type="ingest",
            status="queued",
        )
        db.add(document)
        db.flush()
        job.document_id = document.id
        db.add(job)
        created.append(document)
    db.flush()
    from app.services.pipeline import _sync_processing_status

    _sync_processing_status(db, rfq)
    if rfq.lifecycle_status == "draft":
        rfq.lifecycle_status = "uploaded"
    rfq.version += 1
    audit(
        db, principal, "document.uploaded", "rfq", rfq.id,
        after={"document_ids": [doc.id for doc in created]},
    )
    db.commit()
    for doc in created:
        job = db.scalar(
            select(ProcessingJob).where(
                ProcessingJob.organisation_id == principal.organisation_id,
                ProcessingJob.document_id == doc.id,
                ProcessingJob.status == "queued",
            )
        )
        if job:
            from app.services.pipeline import _process_job
            try:
                _process_job(job.id)
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"Processing failed: {str(e)}")
    return [{
        "id": doc.id,
        "filename": doc.original_filename,
        "original_filename": doc.original_filename,
        "content_type": doc.content_type,
        "size_bytes": doc.size_bytes,
        "sha256": doc.sha256,
        "processing_status": doc.processing_status,
        "status": doc.processing_status,
        "parent_document_id": doc.parent_document_id,
        "attachment_report": doc.attachment_report,
        "created_at": doc.created_at,
    } for doc in created]


@router.get("/rfqs/{rfq_id}/documents")
def list_documents(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    documents = db.scalars(
        select(SourceDocument).where(
            SourceDocument.organisation_id == principal.organisation_id,
            SourceDocument.rfq_id == rfq_id,
        ).order_by(SourceDocument.created_at)
    ).all()
    documents_by_id = {item.id: item for item in documents}
    return _page([{
        "id": item.id,
        "filename": item.original_filename,
        "original_filename": item.original_filename,
        "content_type": item.content_type,
        "size_bytes": item.size_bytes,
        "processing_status": item.processing_status,
        "status": item.processing_status,
        "extraction_warning": item.extraction_warning,
        "parent_document_id": item.parent_document_id,
        "parent_document_name": (
            documents_by_id[item.parent_document_id].original_filename
            if item.parent_document_id in documents_by_id else None
        ),
        "attachment_report": item.attachment_report,
        "uploaded_at": item.created_at,
        "created_at": item.created_at,
    } for item in documents], len(documents), 1, max(len(documents), 20))


def _document_path(document: SourceDocument, org_id: str) -> Path:
    if document.organisation_id != org_id:
        raise HTTPException(status_code=404, detail="Document not found.")
    root = get_settings().storage_path.resolve()
    path = (root / document.storage_key).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Document file not found.")
    return path


@router.get("/documents/{document_id}/download")
def download_document(document_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    document = tenant_record(db, SourceDocument, document_id, principal.organisation_id)
    path = _document_path(document, principal.organisation_id)
    return FileResponse(
        path,
        media_type=document.content_type,
        filename=document.original_filename,
        content_disposition_type="attachment",
    )


@router.get("/documents/{document_id}/preview")
def preview_document(document_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    document = tenant_record(db, SourceDocument, document_id, principal.organisation_id)
    if document.content_type != "application/pdf":
        raise HTTPException(status_code=415, detail="Inline preview currently supports PDF documents only.")
    path = _document_path(document, principal.organisation_id)
    return FileResponse(path, media_type="application/pdf", filename=document.original_filename, content_disposition_type="inline")


@router.post("/documents/{document_id}/manual-review")
def mark_document_manually_reviewed(
    document_id: str,
    body: NotApplicableRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    document = tenant_record(db, SourceDocument, document_id, principal.organisation_id)
    if document.processing_status not in {"needs_attention", "failed"}:
        raise HTTPException(status_code=409, detail="Only documents needing attention can be marked manually reviewed.")
    rfq = tenant_record(db, RFQ, document.rfq_id, principal.organisation_id)
    before = {"processing_status": document.processing_status}
    document.processing_status = "completed"
    document.extraction_warning = f"Manual review recorded: {body.reason}"
    remaining = db.scalar(select(SourceDocument.id).where(
        SourceDocument.organisation_id == principal.organisation_id,
        SourceDocument.rfq_id == rfq.id,
        SourceDocument.id != document.id,
        SourceDocument.processing_status.in_(["queued", "processing", "failed", "needs_attention"]),
    ).limit(1))
    if not remaining:
        rfq.processing_status = "completed"
    audit(db, principal, "document.manual_reviewed", "document", document.id, before=before, after={"processing_status": "completed"}, reason=body.reason)
    db.commit()
    return {"id": document.id, "processing_status": document.processing_status, "extraction_warning": document.extraction_warning}


@router.get("/processing/jobs")
def list_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = 1, page_size: int = 50, limit: int | None = None,
    db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    size = min(limit, 200) if limit else page_size
    offset = pagination(page, size)
    stmt = select(ProcessingJob).where(ProcessingJob.organisation_id == principal.organisation_id)
    if status_filter:
        statuses = [item.strip() for item in status_filter.split(",") if item.strip()]
        stmt = stmt.where(ProcessingJob.status.in_(statuses))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(ProcessingJob.created_at.desc()).offset(offset).limit(size)).all()
    return _page([{
        "id": item.id, "rfq_id": item.rfq_id, "document_id": item.document_id,
        "job_type": item.job_type, "status": item.status, "attempts": item.attempts,
        "error": item.error, "created_at": item.created_at,
    } for item in rows], total, page, size)


@router.get("/processing/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    job = tenant_record(db, ProcessingJob, job_id, principal.organisation_id)
    return {
        "id": job.id, "rfq_id": job.rfq_id, "document_id": job.document_id,
        "job_type": job.job_type, "status": job.status, "attempts": job.attempts,
        "error": job.error, "created_at": job.created_at, "updated_at": job.updated_at,
    }


@router.post("/processing/jobs/{job_id}/retry", status_code=202)
def retry_job(
    job_id: str, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    job = tenant_record(db, ProcessingJob, job_id, principal.organisation_id)
    if job.status != "failed":
        raise HTTPException(status_code=409, detail="Only failed jobs can be retried.")
    job.status = "queued"
    job.error = None
    rfq = tenant_record(db, RFQ, job.rfq_id, principal.organisation_id)
    db.flush()
    from app.services.pipeline import _sync_processing_status

    _sync_processing_status(db, rfq)
    db.commit()
    enqueue(job.id)
    return {"id": job.id, "status": job.status}


@router.get("/rfqs/{rfq_id}/extractions")
def list_extractions(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    fields = db.scalars(
        select(ExtractedField).where(
            ExtractedField.organisation_id == principal.organisation_id,
            ExtractedField.rfq_id == rfq_id,
        ).order_by(ExtractedField.field_name, ExtractedField.created_at)
    ).all()
    return _page([_finding(db, item, "field") for item in fields], len(fields), 1, max(len(fields), 20))


@router.get("/rfqs/{rfq_id}/gaps")
def list_gaps(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    rows = db.scalars(select(GapFinding).where(
        GapFinding.organisation_id == principal.organisation_id, GapFinding.rfq_id == rfq_id
    ).order_by(GapFinding.severity.desc(), GapFinding.created_at)).all()
    return _page([_finding(db, item, "gap") for item in rows], len(rows), 1, max(len(rows), 20))


@router.get("/rfqs/{rfq_id}/conflicts")
def list_conflicts(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    rows = db.scalars(select(ConflictFinding).where(
        ConflictFinding.organisation_id == principal.organisation_id, ConflictFinding.rfq_id == rfq_id
    ).order_by(ConflictFinding.created_at)).all()
    return _page([_finding(db, item, "conflict") for item in rows], len(rows), 1, max(len(rows), 20))


@router.get("/rfqs/{rfq_id}/flags")
def list_flags(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    rows = db.scalars(select(CostDriverFlag).where(
        CostDriverFlag.organisation_id == principal.organisation_id, CostDriverFlag.rfq_id == rfq_id
    ).order_by(CostDriverFlag.category, CostDriverFlag.created_at)).all()
    return _page([_finding(db, item, "flag") for item in rows], len(rows), 1, max(len(rows), 20))


@router.get("/rfqs/{rfq_id}/clarification-draft")
def get_clarification_draft(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    draft = db.scalar(select(ClarificationDraft).where(
        ClarificationDraft.organisation_id == principal.organisation_id,
        ClarificationDraft.rfq_id == rfq.id,
    ))
    if not draft:
        gaps = db.scalars(select(GapFinding).where(
            GapFinding.organisation_id == principal.organisation_id,
            GapFinding.rfq_id == rfq.id,
            GapFinding.status.in_(["open", "uncertain", "unreadable", "needs_review"]),
        )).all()
        subject = f"Clarification request — {rfq.customer_rfq_reference}"
        body = "Hello,\n\nCould you please clarify the following RFQ requirements?\n"
        body += "\n".join(f"- {gap.name}: {gap.explanation or 'Please provide this information.'}" for gap in gaps)
        body += "\n\nThank you."
        return {"subject": subject, "body": body, "text": body}
    return {"id": draft.id, "subject": draft.subject, "body": draft.body, "text": draft.body}


@router.put("/rfqs/{rfq_id}/clarification-draft")
def save_clarification_draft(
    rfq_id: str, body: dict, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    content = body.get("body")
    if not isinstance(content, str) or len(content) > 50_000:
        raise HTTPException(status_code=422, detail="Draft body must be text no longer than 50,000 characters.")
    draft = db.scalar(select(ClarificationDraft).where(
        ClarificationDraft.organisation_id == principal.organisation_id,
        ClarificationDraft.rfq_id == rfq.id,
    ))
    before = {"body": draft.body} if draft else None
    if not draft:
        draft = ClarificationDraft(
            organisation_id=principal.organisation_id, rfq_id=rfq.id,
            subject=f"Clarification request — {rfq.customer_rfq_reference}", body=content,
        )
        db.add(draft)
    else:
        draft.body = content
    audit(db, principal, "clarification_draft.saved", "rfq", rfq.id, before=before, after={"body": content})
    db.commit()
    return {"id": draft.id, "subject": draft.subject, "body": draft.body}


def _find_target(db: Session, target_type: str, target_id: str, org_id: str):
    models = {
        "fields": (ExtractedField, "field"),
        "gaps": (GapFinding, "gap"),
        "conflicts": (ConflictFinding, "conflict"),
        "flags": (CostDriverFlag, "flag"),
    }
    if target_type not in models:
        raise HTTPException(status_code=404, detail="Review target type not found.")
    model, kind = models[target_type]
    return tenant_record(db, model, target_id, org_id), kind


@router.post("/review/{target_type}/{target_id}/decision")
def review_decision(
    target_type: str,
    target_id: str,
    body: DecisionRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    target, kind = _find_target(db, target_type, target_id, principal.organisation_id)
    if target.rfq_id is None:
        raise HTTPException(status_code=404, detail="Review record not found.")
    rfq = tenant_record(db, RFQ, target.rfq_id, principal.organisation_id)
    allowed = {
        "fields": {"confirm", "edit", "reject"},
        "gaps": {"resolve", "reopen"},
        "conflicts": {"resolve", "reopen"},
        "flags": {"confirm", "dismiss", "caveat", "reopen"},
    }[target_type]
    if body.action not in allowed:
        raise HTTPException(status_code=422, detail="Action is not valid for this review item.")
    if body.expected_version is not None and body.expected_version != target.version:
        raise HTTPException(status_code=409, detail="This review item changed. Refresh and review it again.")
    if body.action in {"reject", "dismiss", "resolve"} and not (body.reason or "").strip():
        raise HTTPException(status_code=422, detail="A reason is required for this decision.")
    if body.action == "caveat" and not (body.caveat or body.reason or "").strip():
        raise HTTPException(status_code=422, detail="A caveat is required.")
    if body.action == "edit" and body.value is None:
        raise HTTPException(status_code=422, detail="An edited value is required.")
    if body.action == "resolve" and target_type == "conflicts":
        chosen = body.chosen_value or body.value
        if not chosen:
            raise HTTPException(status_code=422, detail="Choose a value to resolve the conflict.")
        target.chosen_value = chosen
    before = {
        "status": getattr(target, "status", None),
        "value": getattr(target, "raw_value", getattr(target, "chosen_value", None)),
        "reason": getattr(target, "reason", getattr(target, "review_reason", None)),
    }
    if target_type == "fields":
        if body.action == "confirm":
            target.status = "confirmed"
        elif body.action == "edit":
            target.raw_value = body.value
            target.normalised_value = re.sub(r"[^a-z0-9]+", "", (body.value or "").casefold())
            target.status = "edited"
        else:
            target.status = "rejected"
        target.review_reason = body.reason
    elif target_type in {"gaps", "conflicts"}:
        if target_type == "gaps" and body.action == "resolve":
            if target.requirement in {"required", "conditional"} and not (body.value or "").strip():
                raise HTTPException(status_code=422, detail="A resolved value is required; use not-applicable when it does not apply.")
            if body.value is not None:
                target.resolved_value = body.value
        target.status = "resolved" if body.action == "resolve" else "open"
        target.reason = body.reason
    else:
        if body.action == "confirm":
            target.status = "confirmed"
        elif body.action == "dismiss":
            target.status = "dismissed"
        elif body.action == "caveat":
            target.status = "caveat_added"
            target.caveat = body.caveat or body.reason
        else:
            target.status = "needs_review"
        if body.reason:
            target.caveat = body.reason
    target.version += 1
    after = {
        "status": getattr(target, "status", None),
        "value": getattr(target, "raw_value", getattr(target, "chosen_value", None)),
        "reason": getattr(target, "reason", getattr(target, "review_reason", None)),
    }
    from app.models import ReviewDecision

    db.add(ReviewDecision(
        organisation_id=principal.organisation_id,
        rfq_id=rfq.id,
        actor_id=principal.user.id,
        target_type=target_type,
        target_id=target.id,
        action=body.action,
        before=before,
        after=after,
        reason=body.reason or body.caveat,
    ))
    audit(db, principal, f"review.{body.action}", target_type, target.id, before=before, after=after, reason=body.reason or body.caveat)
    if body.action in {"resolve", "reopen", "not_applicable"}:
        rfq.version += 1
    db.flush()
    if target_type in {"fields", "gaps"}:
        from app.services.pipeline import _build_conflicts, _evaluate_gaps

        if target_type == "fields":
            _build_conflicts(db, rfq)
        _evaluate_gaps(db, rfq)
    db.commit()
    return _finding(db, target, kind)


@router.post("/review/gaps/{gap_id}/not-applicable")
def gap_not_applicable(
    gap_id: str,
    body: NotApplicableRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    gap = tenant_record(db, GapFinding, gap_id, principal.organisation_id)
    before = {"status": gap.status, "reason": gap.reason}
    gap.status = "not_applicable"
    gap.reason = body.reason
    gap.version += 1
    from app.models import ReviewDecision

    db.add(ReviewDecision(
        organisation_id=principal.organisation_id,
        rfq_id=gap.rfq_id,
        actor_id=principal.user.id,
        target_type="gaps",
        target_id=gap.id,
        action="not_applicable",
        before=before,
        after={"status": gap.status, "reason": gap.reason},
        reason=body.reason,
    ))
    audit(db, principal, "gap.not_applicable", "gap", gap.id, before=before, after={"status": gap.status}, reason=body.reason)
    db.commit()
    return _finding(db, gap, "gap")


@router.get("/rfqs/{rfq_id}/revisions")
def list_revisions(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    documents = db.scalars(select(SourceDocument).where(
        SourceDocument.organisation_id == principal.organisation_id,
        SourceDocument.rfq_id == rfq_id,
        SourceDocument.content_type == "application/pdf",
    ).order_by(SourceDocument.created_at)).all()
    result = []
    for doc in documents:
        revision_fields = db.scalars(select(ExtractedField).where(
            ExtractedField.organisation_id == principal.organisation_id,
            ExtractedField.rfq_id == rfq_id,
            ExtractedField.field_name == "revision",
            ExtractedField.evidence_id.in_(select(EvidenceReference.id).where(EvidenceReference.document_id == doc.id)),
        )).all()
        part_revisions = db.scalars(select(PartRevision).where(
            PartRevision.organisation_id == principal.organisation_id,
            PartRevision.document_id == doc.id,
        )).all()
        revision_labels = []
        for item in part_revisions:
            part = db.get(Part, item.part_id)
            revision_labels.append({
                "id": item.id,
                "part_number": part.part_number if part else None,
                "drawing_number": part.drawing_number if part else None,
                "namespace": item.revision_namespace,
                "label": item.revision_label,
                "status": item.status,
            })
        if not revision_labels:
            revision_labels = [
                {
                    "part_number": None,
                    "drawing_number": None,
                    "namespace": item.revision_namespace,
                    "label": item.raw_value,
                    "status": item.status,
                }
                for item in revision_fields
            ]
        revision_field = revision_fields[0] if len(revision_fields) == 1 else None
        single_label = revision_field.raw_value if revision_field else (
            revision_labels[0]["label"] if len(revision_labels) == 1 else None
        )
        result.append({
            "id": doc.id,
            "document_id": doc.id,
            "revision": single_label,
            "revision_namespace": revision_field.revision_namespace if revision_field else (
                revision_labels[0]["namespace"] if len(revision_labels) == 1 else None
            ),
            "revision_labels": revision_labels,
            "label": single_label or doc.original_filename,
            "document_name": doc.original_filename,
            "status": doc.processing_status,
        })
    return _page(result, len(result), 1, max(len(result), 20))


@router.post("/rfqs/{rfq_id}/revisions/{revision_id}/designate-current")
def designate_current_revision(
    rfq_id: str,
    revision_id: str,
    body: RevisionDesignationRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    revision = tenant_record(db, PartRevision, revision_id, principal.organisation_id)
    if revision.rfq_id != rfq.id or revision.revision_namespace != "drawing":
        raise HTTPException(status_code=404, detail="Drawing revision was not found in this RFQ.")
    if revision.status == "instruction":
        raise HTTPException(status_code=422, detail="Select a drawing document, not a customer revision instruction.")
    if revision.status == "current":
        raise HTTPException(status_code=409, detail="This drawing is already designated as current.")

    related = db.scalars(select(PartRevision).where(
        PartRevision.organisation_id == principal.organisation_id,
        PartRevision.rfq_id == rfq.id,
        PartRevision.part_id == revision.part_id,
        PartRevision.revision_namespace == revision.revision_namespace,
        PartRevision.status != "instruction",
    )).all()
    before = [
        {"revision_id": item.id, "label": item.revision_label, "status": item.status}
        for item in related
    ]
    for item in related:
        if item.id == revision.id:
            item.status = "current"
        elif item.status != "superseded":
            item.status = "historical"

    fields = db.scalars(select(ExtractedField).where(
        ExtractedField.organisation_id == principal.organisation_id,
        ExtractedField.rfq_id == rfq.id,
        ExtractedField.part_id == revision.part_id,
        ExtractedField.revision_namespace == revision.revision_namespace,
        ExtractedField.status.notin_(["rejected", "needs_review"]),
    )).all()
    for field in fields:
        old_status = field.status
        field.status = "needs_review"
        field.review_reason = "Re-review against the newly designated current drawing."
        field.version += 1
        audit(
            db, principal, "field.reopened_for_revision", "field", field.id,
            before={"status": old_status},
            after={"status": field.status, "revision_label": field.revision_label},
            reason=body.reason,
        )

    flags = db.scalars(select(CostDriverFlag).where(
        CostDriverFlag.organisation_id == principal.organisation_id,
        CostDriverFlag.rfq_id == rfq.id,
        CostDriverFlag.part_id == revision.part_id,
        CostDriverFlag.status != "dismissed",
    )).all()
    for flag in flags:
        old = {"status": flag.status, "stale": flag.stale}
        flag.status = "needs_review"
        flag.stale = True
        flag.version += 1
        audit(
            db, principal, "flag.reopened_for_revision", "flag", flag.id,
            before=old, after={"status": flag.status, "stale": True}, reason=body.reason,
        )

    from app.services.pipeline import _build_conflicts, _evaluate_gaps

    _build_conflicts(db, rfq)
    _evaluate_gaps(db, rfq)
    audit(
        db, principal, "revision.designated_current", "part_revision", revision.id,
        before={"revisions": before},
        after={
            "current_revision_id": revision.id,
            "revision_label": revision.revision_label,
            "document_id": revision.document_id,
        },
        reason=body.reason,
    )
    rfq.version += 1
    db.commit()
    return {
        "revision_id": revision.id,
        "part_id": revision.part_id,
        "revision_label": revision.revision_label,
        "status": revision.status,
    }


def _visual_difference(old_page, new_page):
    import numpy as np

    if abs(old_page.rotation - new_page.rotation) > 0:
        return None, "Page rotation differs; visual alignment needs manual review."
    if abs(old_page.rect.width - new_page.rect.width) > 2 or abs(old_page.rect.height - new_page.rect.height) > 2:
        return None, "Page dimensions differ; visual alignment needs manual review."
    scale = fitz.Matrix(0.35, 0.35)
    old_pix = old_page.get_pixmap(matrix=scale, colorspace=fitz.csRGB, alpha=False)
    new_pix = new_page.get_pixmap(matrix=scale, colorspace=fitz.csRGB, alpha=False)
    if old_pix.width != new_pix.width or old_pix.height != new_pix.height or old_pix.n != new_pix.n:
        return None, "Raster dimensions differ; visual alignment needs manual review."
    old = np.frombuffer(old_pix.samples, dtype=np.uint8).reshape(old_pix.height, old_pix.width, old_pix.n)
    new = np.frombuffer(new_pix.samples, dtype=np.uint8).reshape(new_pix.height, new_pix.width, new_pix.n)
    changed = np.max(np.abs(old.astype(np.int16) - new.astype(np.int16)), axis=2) > 45
    ys, xs = np.where(changed)
    if len(xs) < 12:
        return None, None
    rect = fitz.Rect(
        float(xs.min()) / 0.35,
        float(ys.min()) / 0.35,
        float(xs.max() + 1) / 0.35,
        float(ys.max() + 1) / 0.35,
    )
    return rect, None


def _revision_line_boxes(page) -> dict[str, list[float]]:
    result = {}
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
            if text:
                result[re.sub(r"\s+", " ", text).casefold()] = [float(value) for value in line.get("bbox", [])]
    return result


def _affected_revision_fields(text: str) -> list[str]:
    normalized = text.casefold()
    fields = []
    if re.search(r"\b(?:slot|slots|pitch|centre|center|position)\b", normalized):
        fields.append("slot_position")
    if re.search(r"\b(?:tolerance|tol\.?)\b", normalized):
        fields.append("tolerance")
    if re.search(r"\bthickness\b", normalized):
        fields.append("thickness")
    if re.search(r"\b(?:material|grade)\b", normalized):
        fields.append("material")
    return fields


def _revision_document_info(db: Session, document: SourceDocument, org_id: str) -> dict:
    revisions = db.scalars(select(PartRevision).where(
        PartRevision.organisation_id == org_id,
        PartRevision.document_id == document.id,
    )).all()
    part_ids = {revision.part_id for revision in revisions}
    if not part_ids:
        part_ids = set(db.scalars(select(ExtractedField.part_id).where(
            ExtractedField.organisation_id == org_id,
            ExtractedField.rfq_id == document.rfq_id,
            ExtractedField.field_name == "revision",
            ExtractedField.part_id.is_not(None),
            ExtractedField.evidence_id.in_(select(EvidenceReference.id).where(
                EvidenceReference.document_id == document.id
            )),
        )).all())
    part_id = next(iter(part_ids)) if len(part_ids) == 1 else None
    revision_fields = db.scalars(select(ExtractedField).where(
        ExtractedField.organisation_id == org_id,
        ExtractedField.rfq_id == document.rfq_id,
        ExtractedField.field_name == "revision",
        ExtractedField.evidence_id.in_(select(EvidenceReference.id).where(
            EvidenceReference.document_id == document.id
        )),
    )).all()
    revision_field = next((item for item in revision_fields if item.revision_namespace == "drawing"), None)
    if not revision_field and revision_fields:
        revision_field = revision_fields[0]
    revision = next(
        (item for item in revisions if item.part_id == part_id),
        None,
    )
    return {
        "part_id": part_id,
        "part_ids": sorted(part_ids),
        "label": (revision.revision_label if revision else None)
        or (revision_field.raw_value if revision_field else None),
        "namespace": (revision.revision_namespace if revision else None)
        or (revision_field.revision_namespace if revision_field else None),
    }


@router.post("/rfqs/{rfq_id}/revision-comparisons", status_code=201)
def compare_revisions(
    rfq_id: str, body: RevisionCompareRequest, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    old_doc = tenant_record(db, SourceDocument, body.from_revision_id, principal.organisation_id)
    new_doc = tenant_record(db, SourceDocument, body.to_revision_id, principal.organisation_id)
    if old_doc.rfq_id != rfq.id or new_doc.rfq_id != rfq.id:
        raise HTTPException(status_code=404, detail="Revision documents must belong to this RFQ.")
    if old_doc.id == new_doc.id:
        raise HTTPException(status_code=422, detail="Choose two different revision documents.")
    old_info = _revision_document_info(db, old_doc, principal.organisation_id)
    new_info = _revision_document_info(db, new_doc, principal.organisation_id)
    old_part, new_part = old_info["part_id"], new_info["part_id"]
    if old_part and new_part and old_part != new_part:
        raise HTTPException(status_code=422, detail="Revision documents must belong to the same part.")
    if len(old_info["part_ids"]) > 1 or len(new_info["part_ids"]) > 1:
        raise HTTPException(status_code=422, detail="Revision comparison needs documents with an unambiguous single-part association.")
    comparison_part_id = old_part or new_part
    if not old_doc.original_filename.lower().endswith(".pdf") or not new_doc.original_filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Revision comparison currently supports PDF documents only.")
    root = get_settings().storage_path
    try:
        old_pdf = fitz.open(root / old_doc.storage_key)
        new_pdf = fitz.open(root / new_doc.storage_key)
    except Exception:
        raise HTTPException(status_code=422, detail="One or both revision PDFs are corrupt or unreadable.")
    changes = []
    warnings = []
    if old_info["namespace"] and new_info["namespace"] and old_info["namespace"] != new_info["namespace"]:
        warnings.append(
            f"Document revision namespaces differ ({old_info['namespace']} vs {new_info['namespace']}); "
            "these labels are not treated as equivalent."
        )
    visual_change_detected = False
    pages = min(old_pdf.page_count, new_pdf.page_count)
    for index in range(pages):
        old_page, new_page = old_pdf[index], new_pdf[index]
        old_lines = [line.strip() for line in old_page.get_text().splitlines() if line.strip()]
        new_lines = [line.strip() for line in new_page.get_text().splitlines() if line.strip()]
        removed = [line for line in old_lines if line not in new_lines]
        added = [line for line in new_lines if line not in old_lines]
        old_boxes, new_boxes = _revision_line_boxes(old_page), _revision_line_boxes(new_page)
        for kind, lines, source_doc, line_boxes in (
            ("removed_text", removed, old_doc, old_boxes),
            ("added_text", added, new_doc, new_boxes),
        ):
            for line in lines[:100]:
                changes.append({
                    "id": new_id(), "status": kind, "name": line[:180], "page": index + 1,
                    "document_id": source_doc.id,
                    "affected_fields": _affected_revision_fields(line),
                    "region": line_boxes.get(re.sub(r"\s+", " ", line).casefold()),
                    "evidence": {
                        "document_id": source_doc.id, "document_name": source_doc.original_filename,
                        "page": index + 1, "excerpt": line[:1000], "method": "pdf_text",
                        "region": line_boxes.get(re.sub(r"\s+", " ", line).casefold()),
                    },
                })
        region, warning = _visual_difference(old_page, new_page)
        if warning:
            warnings.append(warning)
        if region:
            visual_change_detected = True
            new_page.draw_rect(region, color=(0.85, 0.15, 0.12), width=1.4, overlay=True)
            changes.append({
                "id": new_id(), "status": "visual_difference", "name": "Changed visual region",
                "page": index + 1, "region": [region.x0, region.y0, region.x1, region.y1],
                "document_id": new_doc.id, "affected_fields": [],
                "evidence": {
                    "document_id": new_doc.id, "document_name": new_doc.original_filename,
                    "page": index + 1, "region": [region.x0, region.y0, region.x1, region.y1],
                    "excerpt": "Raster difference detected; alignment is not guaranteed.",
                    "method": "pixel_diff", "confidence": 0.5,
                },
            })
    for index in range(pages, new_pdf.page_count):
        changes.append({
            "id": new_id(), "status": "added_page", "name": f"Added page {index + 1}",
            "document_id": new_doc.id, "affected_fields": [],
            "page": index + 1, "evidence": {
                "document_id": new_doc.id, "document_name": new_doc.original_filename,
                "page": index + 1, "excerpt": "Page is present only in the new revision.",
                "method": "pdf_page_count",
            },
        })
    for index in range(pages, old_pdf.page_count):
        changes.append({
            "id": new_id(), "status": "removed_page", "name": f"Removed page {index + 1}",
            "document_id": old_doc.id, "affected_fields": [],
            "page": index + 1, "evidence": {
                "document_id": old_doc.id, "document_name": old_doc.original_filename,
                "page": index + 1, "excerpt": "Page is present only in the old revision.",
                "method": "pdf_page_count",
            },
        })
    if old_pdf.page_count != new_pdf.page_count:
        warnings.append(f"Page count changed from {old_pdf.page_count} to {new_pdf.page_count}; unmatched pages need manual review.")
    if visual_change_detected:
        warnings.append(
            "Visual changes are pixel-level regions only; alignment may be uncertain for schematic or raster drawings. "
            "No dimensional or manufacturing interpretation was performed."
        )
    if not changes:
        warnings.append("No differences were detected; verify page alignment and source quality manually.")
    report_id = new_id()
    report_rel = f"reports/{report_id}.pdf"
    report_path = root / report_rel
    report_path.parent.mkdir(parents=True, exist_ok=True)
    new_pdf.save(report_path, garbage=4, deflate=True)
    old_pdf.close()
    new_pdf.close()
    warning_text = " ".join(dict.fromkeys(warnings)) or "Text and raster comparison completed. Confirm changed areas manually."
    comparison = RevisionComparison(
        organisation_id=principal.organisation_id,
        rfq_id=rfq.id,
        part_id=comparison_part_id,
        from_document_id=old_doc.id,
        to_document_id=new_doc.id,
        from_revision_label=old_info["label"],
        to_revision_label=new_info["label"],
        status="completed",
        warning=warning_text,
        report_key=report_rel,
        changes=changes,
    )
    db.add(comparison)
    db.flush()
    for change in changes:
        evidence = change.get("evidence") or {}
        db.add(RevisionChangeItem(
            organisation_id=principal.organisation_id,
            comparison_id=comparison.id,
            document_id=change.get("document_id"),
            change_type=change["status"],
            description=change["name"],
            affected_fields=change.get("affected_fields", []),
            page=evidence.get("page"),
            bbox=change.get("region") or evidence.get("region"),
            excerpt=evidence.get("excerpt"),
            confidence=evidence.get("confidence"),
        ))
    stale_flags = db.scalars(select(CostDriverFlag).where(
        CostDriverFlag.organisation_id == principal.organisation_id,
        CostDriverFlag.rfq_id == rfq.id,
        CostDriverFlag.part_id == comparison_part_id,
        CostDriverFlag.status != "dismissed",
    )).all() if comparison_part_id else []
    for flag in stale_flags:
        before = {"status": flag.status, "stale": flag.stale, "revision_label": flag.revision_label}
        flag.stale = True
        flag.status = "needs_review"
        flag.version += 1
        audit(
            db, principal, "flag.reopened_for_revision", "flag", flag.id,
            before=before, after={"status": flag.status, "stale": True},
            reason="A related revision comparison may affect this finding.",
        )
    if comparison_part_id:
        affected = {
            field_name for change in changes for field_name in change.get("affected_fields", [])
        }
        if affected:
            affected_fields = db.scalars(select(ExtractedField).where(
                ExtractedField.organisation_id == principal.organisation_id,
                ExtractedField.rfq_id == rfq.id,
                ExtractedField.part_id == comparison_part_id,
                ExtractedField.field_name.in_(affected),
            )).all()
            for field in affected_fields:
                before = {"status": field.status, "review_reason": field.review_reason}
                if field.status not in {"rejected", "needs_review"}:
                    field.status = "needs_review"
                    field.review_reason = "Re-review this field against the recorded drawing revision changes."
                    field.version += 1
                    audit(
                        db, principal, "field.reopened_for_revision", "field", field.id,
                        before=before, after={"status": field.status, "review_reason": field.review_reason},
                    )
    audit(db, principal, "revision.compared", "revision_comparison", comparison.id, after={"change_count": len(changes)})
    db.commit()
    return {
        "id": comparison.id, "status": comparison.status, "warning": comparison.warning,
        "part_id": comparison.part_id,
        "from_document": {"id": old_doc.id, "name": old_doc.original_filename, "revision": old_info["label"], "namespace": old_info["namespace"]},
        "to_document": {"id": new_doc.id, "name": new_doc.original_filename, "revision": new_info["label"], "namespace": new_info["namespace"]},
        "changes": comparison.changes, "report_url": f"/api/v1/revision-comparisons/{comparison.id}/report",
    }


@router.get("/rfqs/{rfq_id}/revision-comparisons")
def list_comparisons(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    rows = db.scalars(select(RevisionComparison).where(
        RevisionComparison.organisation_id == principal.organisation_id,
        RevisionComparison.rfq_id == rfq_id,
    ).order_by(RevisionComparison.created_at.desc())).all()
    result = []
    for item in rows:
        from_doc = db.get(SourceDocument, item.from_document_id)
        to_doc = db.get(SourceDocument, item.to_document_id)
        part = db.get(Part, item.part_id) if item.part_id else None
        result.append({
            "id": item.id, "status": item.status, "warning": item.warning,
            "part_number": part.part_number if part else None,
            "drawing_number": part.drawing_number if part else None,
            "from_document_id": item.from_document_id,
            "from_document_name": from_doc.original_filename if from_doc else None,
            "from_revision_label": item.from_revision_label,
            "to_document_id": item.to_document_id,
            "to_document_name": to_doc.original_filename if to_doc else None,
            "to_revision_label": item.to_revision_label,
            "changes": item.changes, "report_url": f"/api/v1/revision-comparisons/{item.id}/report",
        })
    return _page(result, len(rows), 1, max(len(rows), 20))


@router.get("/revision-comparisons/{comparison_id}/report")
def comparison_report(
    comparison_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    comparison = tenant_record(db, RevisionComparison, comparison_id, principal.organisation_id)
    if not comparison.report_key:
        raise HTTPException(status_code=404, detail="Revision report is not available.")
    path = (get_settings().storage_path / comparison.report_key).resolve()
    if get_settings().storage_path.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Revision report file not found.")
    return FileResponse(path, media_type="application/pdf", filename=f"revision-comparison-{comparison.id}.pdf")


def _quote_match(db: Session, rfq: RFQ, org_id: str):
    fields = db.scalars(select(ExtractedField).where(
        ExtractedField.organisation_id == org_id, ExtractedField.rfq_id == rfq.id
    )).all()
    values = {}
    for field in fields:
        if field.field_name not in values or field.status in {"confirmed", "edited"}:
            values[field.field_name] = field.raw_value
    query_part = values.get("part_number")
    query_desc = (values.get("description") or "").casefold()
    query_material = (values.get("material") or "").casefold()
    quotes = db.scalars(select(HistoricalQuote).where(HistoricalQuote.organisation_id == org_id)).all()
    results = []
    for quote in quotes:
        reasons = []
        score = 0.0
        if query_part and quote.part_number:
            qnorm = re.sub(r"[^a-z0-9]", "", query_part.casefold())
            pnorm = re.sub(r"[^a-z0-9]", "", quote.part_number.casefold())
            if qnorm == pnorm:
                score = 1.0
                reasons.append("Exact part number")
            elif re.sub(r"(?:rev|revision)[a-z0-9]+$", "", qnorm) == re.sub(r"(?:rev|revision)[a-z0-9]+$", "", pnorm):
                score = max(score, 0.8)
                reasons.append("Part number matches after revision suffix normalization")
        quote_desc = (quote.description or "").casefold()
        query_tokens = set(re.findall(r"[a-z0-9]{3,}", query_desc))
        quote_tokens = set(re.findall(r"[a-z0-9]{3,}", quote_desc))
        if query_tokens and quote_tokens:
            overlap = len(query_tokens & quote_tokens) / max(len(query_tokens | quote_tokens), 1)
            if overlap >= 0.2:
                score = max(score, overlap)
                reasons.append(f"Description similarity ({overlap:.0%} token overlap)")
        if query_material and quote.material and query_material in quote.material.casefold():
            score = max(score, 0.25)
            reasons.append("Material matches")
        if rfq.process and quote.process and rfq.process.casefold() == quote.process.casefold():
            score = max(score, 0.15)
            reasons.append("Process matches")
        if score >= 0.2:
            results.append((score, quote, reasons))
    results.sort(key=lambda result: (result[0], result[1].quote_date or ""), reverse=True)
    return [{
        "id": quote.id, "name": quote.quote_reference or quote.part_number or "Historical quote",
        "field_name": quote.quote_reference, "category": quote.customer,
        "part_number": quote.part_number, "explanation": quote.description,
        "reason": "; ".join(reasons), "status": f"{score:.2f} similarity",
        "value": quote.quote_date,
        "chosen_value": f"{quote.recorded_price} {quote.currency or ''}".strip() if quote.recorded_price is not None else None,
        "candidates": [{"value": quote.quantity}],
        "match_score": score, "quantity": quote.quantity,
        "recorded_price": str(quote.recorded_price) if quote.recorded_price is not None else None,
        "currency": quote.currency, "outcome": quote.outcome,
        "assumptions": quote.assumptions, "historical_only": True,
    } for score, quote, reasons in results[:10]]


@router.get("/rfqs/{rfq_id}/similar-quotes")
def similar_quotes(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rfq = tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    matches = _quote_match(db, rfq, principal.organisation_id)
    for item in matches:
        quote_id = item["id"]
        row = db.scalar(select(SimilarityMatch).where(
            SimilarityMatch.organisation_id == principal.organisation_id,
            SimilarityMatch.rfq_id == rfq.id,
            SimilarityMatch.quote_id == quote_id,
        ))
        if row:
            row.score = Decimal(str(item["match_score"]))
            row.reasons = item["reason"].split("; ") if item["reason"] else []
        else:
            db.add(SimilarityMatch(
                organisation_id=principal.organisation_id,
                rfq_id=rfq.id,
                quote_id=quote_id,
                score=Decimal(str(item["match_score"])),
                reasons=item["reason"].split("; ") if item["reason"] else [],
            ))
    if matches:
        db.commit()
    return _page(matches, len(matches), 1, max(len(matches), 20))


def _checklist_template(db: Session, item: ChecklistTemplate):
    count = db.scalar(select(func.count(ChecklistItem.id)).where(ChecklistItem.template_id == item.id)) or 0
    return {
        "id": item.id, "name": item.name, "process": item.process,
        "enabled": item.enabled, "item_count": count,
        "created_at": item.created_at, "updated_at": item.updated_at,
    }


@router.get("/checklists")
def list_checklists(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rows = db.scalars(select(ChecklistTemplate).where(
        ChecklistTemplate.organisation_id == principal.organisation_id
    ).order_by(ChecklistTemplate.process, ChecklistTemplate.name)).all()
    return _page([_checklist_template(db, item) for item in rows], len(rows), 1, max(len(rows), 20))


@router.post("/checklists", status_code=201)
def create_checklist(
    body: ChecklistCreate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    template = ChecklistTemplate(
        organisation_id=principal.organisation_id, name=body.name, process=body.process
    )
    db.add(template)
    db.flush()
    for raw_item in body.items:
        try:
            item = ChecklistItemCreate.model_validate(raw_item)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Invalid checklist item: {exc}")
        db.add(ChecklistItem(organisation_id=principal.organisation_id, template_id=template.id, **item.model_dump()))
    db.flush()
    _reevaluate_process_gaps(db, principal.organisation_id, template.process)
    audit(db, principal, "checklist.created", "checklist", template.id, after={"name": template.name, "process": template.process})
    db.commit()
    db.refresh(template)
    return _checklist_template(db, template)


@router.get("/checklists/{template_id}")
def get_checklist(template_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    return _checklist_template(db, tenant_record(db, ChecklistTemplate, template_id, principal.organisation_id))


@router.patch("/checklists/{template_id}")
def update_checklist(
    template_id: str, body: dict, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    template = tenant_record(db, ChecklistTemplate, template_id, principal.organisation_id)
    if "enabled" not in body or not isinstance(body["enabled"], bool):
        raise HTTPException(status_code=422, detail="Only the boolean enabled property is supported here.")
    before = {"enabled": template.enabled}
    template.enabled = body["enabled"]
    audit(db, principal, "checklist.updated", "checklist", template.id, before=before, after={"enabled": template.enabled})
    db.flush()
    if not template.enabled:
        item_ids = select(ChecklistItem.id).where(
            ChecklistItem.organisation_id == principal.organisation_id,
            ChecklistItem.template_id == template.id,
        )
        findings = db.scalars(select(GapFinding).where(
            GapFinding.organisation_id == principal.organisation_id,
            GapFinding.item_id.in_(item_ids),
            GapFinding.status.in_(["open", "found_unconfirmed", "uncertain", "unreadable", "needs_review", "conflicting"]),
        )).all()
        for finding in findings:
            finding.status = "not_applicable"
            finding.reason = "Checklist template is disabled."
            finding.version += 1
    else:
        _reevaluate_process_gaps(db, principal.organisation_id, template.process)
    db.commit()
    return _checklist_template(db, template)


@router.get("/checklists/{template_id}/items")
def list_checklist_items(template_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, ChecklistTemplate, template_id, principal.organisation_id)
    rows = db.scalars(select(ChecklistItem).where(
        ChecklistItem.organisation_id == principal.organisation_id,
        ChecklistItem.template_id == template_id,
    ).order_by(ChecklistItem.created_at)).all()
    return _page([{
        "id": item.id, "name": item.name, "field_name": item.field_name,
        "requirement": item.requirement, "type": item.requirement, "condition": item.condition,
        "severity": item.severity, "explanation": item.explanation, "enabled": item.enabled,
    } for item in rows], len(rows), 1, max(len(rows), 20))


def _reevaluate_process_gaps(db: Session, organisation_id: str, process: str) -> None:
    rfqs = db.scalars(select(RFQ).where(
        RFQ.organisation_id == organisation_id,
        RFQ.process == process,
    )).all()
    from app.services.pipeline import _evaluate_gaps

    for rfq in rfqs:
        _evaluate_gaps(db, rfq)


@router.post("/checklists/{template_id}/items", status_code=201)
def create_checklist_item(
    template_id: str, body: ChecklistItemCreate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    template = tenant_record(db, ChecklistTemplate, template_id, principal.organisation_id)
    if body.requirement not in {"required", "conditional", "optional"}:
        raise HTTPException(status_code=422, detail="Requirement must be required, conditional or optional.")
    if body.requirement == "conditional" and not body.condition:
        raise HTTPException(status_code=422, detail="Conditional checklist items need a condition expression.")
    if body.condition and not re.fullmatch(r"\s*[a-zA-Z_][a-zA-Z0-9_]*\s*(==|!=|contains)\s*['\"][^'\"]{1,100}['\"]\s*", body.condition):
        raise HTTPException(status_code=422, detail="Condition must use field == 'value', field != 'value', or field contains 'value'.")
    item = ChecklistItem(organisation_id=principal.organisation_id, template_id=template.id, **body.model_dump())
    db.add(item)
    db.flush()
    _reevaluate_process_gaps(db, principal.organisation_id, template.process)
    audit(db, principal, "checklist_item.created", "checklist_item", item.id, after=body.model_dump())
    db.commit()
    db.refresh(item)
    return {
        "id": item.id, "name": item.name, "field_name": item.field_name, "requirement": item.requirement,
        "condition": item.condition, "severity": item.severity, "explanation": item.explanation, "enabled": item.enabled,
    }


def _validate_pattern(pattern: str):
    if len(pattern) > 200 or re.search(r"\([^)]*[+*][^)]*\)[+*{]", pattern):
        raise HTTPException(status_code=422, detail="Pattern is too complex or may have unsafe nested repetition.")
    try:
        re.compile(pattern, re.I)
    except re.error as exc:
        raise HTTPException(status_code=422, detail=f"Invalid pattern: {exc}")


@router.get("/cost-driver-rules")
def list_cost_driver_rules(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rows = db.scalars(select(CostDriverRule).where(
        CostDriverRule.organisation_id == principal.organisation_id
    ).order_by(CostDriverRule.category, CostDriverRule.name)).all()
    return _page([{
        "id": item.id, "name": item.name, "category": item.category, "pattern": item.pattern,
        "severity": item.severity, "process": item.process, "caveat_template": item.caveat_template,
        "enabled": item.enabled, "version": item.version,
    } for item in rows], len(rows), 1, max(len(rows), 20))


@router.post("/cost-driver-rules", status_code=201)
def create_cost_driver_rule(
    body: RuleCreate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    _validate_pattern(body.pattern)
    if body.severity not in {"info", "warning", "critical"}:
        raise HTTPException(status_code=422, detail="Severity must be info, warning or critical.")
    rule = CostDriverRule(organisation_id=principal.organisation_id, **body.model_dump())
    db.add(rule)
    audit(db, principal, "cost_rule.created", "cost_driver_rule", rule.id, after=body.model_dump())
    db.commit()
    db.refresh(rule)
    return {
        "id": rule.id, "name": rule.name, "category": rule.category, "pattern": rule.pattern,
        "severity": rule.severity, "process": rule.process, "enabled": rule.enabled,
    }


@router.patch("/cost-driver-rules/{rule_id}")
def update_cost_driver_rule(
    rule_id: str, body: dict, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    rule = tenant_record(db, CostDriverRule, rule_id, principal.organisation_id)
    if set(body) != {"enabled"} or not isinstance(body["enabled"], bool):
        raise HTTPException(status_code=422, detail="Only the boolean enabled property is supported here.")
    before = {"enabled": rule.enabled}
    rule.enabled = body["enabled"]
    rule.version += 1
    audit(db, principal, "cost_rule.updated", "cost_driver_rule", rule.id, before=before, after={"enabled": rule.enabled})
    db.commit()
    return {
        "id": rule.id, "name": rule.name, "category": rule.category, "pattern": rule.pattern,
        "severity": rule.severity, "enabled": rule.enabled, "version": rule.version,
    }


QUOTE_COLUMNS = [
    "quote_reference", "quote_date", "customer", "part_number", "description",
    "material", "process", "quantity", "recorded_price", "currency", "outcome", "assumptions",
]


@router.post("/quote-history/imports/preview")
async def quote_import_preview(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    filename, content, _content_type, _size = await store_upload(file)
    extension = Path(filename).suffix.lower()
    columns: list[str] = []
    rows: list[dict] = []
    errors: list[dict] = []
    if extension == ".csv":
        decoded = content.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(decoded))
        columns = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]
    elif extension == ".xlsx":
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheet = workbook.active
        values = list(sheet.iter_rows(values_only=True))
        if values:
            columns = [str(value).strip() if value is not None else "" for value in values[0]]
            columns = [value or f"Column {index + 1}" for index, value in enumerate(columns)]
            for row_number, values_row in enumerate(values[1:], start=2):
                row = {column: (str(values_row[index]).strip() if index < len(values_row) and values_row[index] is not None else "") for index, column in enumerate(columns)}
                if any(row.values()):
                    rows.append(row)
        workbook.close()
    elif extension == ".pdf":
        try:
            pdf = fitz.open(stream=content, filetype="pdf")
            text = "\n".join(page.get_text() for page in pdf)
            pdf.close()
        except Exception:
            raise HTTPException(status_code=422, detail="PDF quote history is corrupt or unreadable.")
        labels = {
            "quote reference": "quote_reference", "quote ref": "quote_reference",
            "quote date": "quote_date", "date": "quote_date", "customer": "customer",
            "part number": "part_number", "part no": "part_number", "description": "description",
            "material": "material", "process": "process", "quantity": "quantity", "qty": "quantity",
            "recorded price": "recorded_price", "price": "recorded_price", "currency": "currency",
            "outcome": "outcome", "assumptions": "assumptions",
        }
        records: list[dict] = []
        current: dict = {}
        for line in (line.strip() for line in text.splitlines() if line.strip()):
            match = re.match(r"^\s*([A-Za-z][A-Za-z ]{1,40})\s*[:=]\s*(.*?)\s*$", line)
            if not match:
                continue
            label, value = match.groups()
            field_name = labels.get(re.sub(r"\s+", " ", label.casefold()).strip())
            if not field_name or not value:
                continue
            if field_name == "part_number" and current.get("part_number"):
                records.append(current)
                current = {}
            current[field_name] = value
        if current:
            records.append(current)
        columns = QUOTE_COLUMNS
        rows = records
        if not rows:
            errors.append({
                "row": 0,
                "message": "This PDF layout has no supported labelled quote fields. Import CSV/XLSX or use labelled Quote reference / Part number / Price entries.",
            })
    else:
        raise HTTPException(status_code=415, detail="Historical imports support CSV, XLSX and text-based PDF.")
    if not columns:
        errors.append({"row": 1, "message": "The file has no header row."})
    rows = rows[:10_000]
    mapping = {}
    lower_columns = {column.casefold().replace(" ", "_"): column for column in columns}
    for quote_column in QUOTE_COLUMNS:
        if quote_column in lower_columns:
            mapping[quote_column] = lower_columns[quote_column]
    batch = QuoteImportBatch(
        organisation_id=principal.organisation_id,
        created_by=principal.user.id,
        filename=filename,
        columns=columns,
        rows=rows,
        errors=errors,
        mappings=mapping,
        status="preview",
    )
    db.add(batch)
    db.commit()
    return {
        "id": batch.id, "columns": columns, "rows": rows[:10], "errors": errors,
        "mappings": mapping, "total_rows": len(rows),
    }


@router.post("/quote-history/imports/{batch_id}/confirm")
def confirm_quote_import(
    batch_id: str, body: QuoteImportConfirm, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    batch = tenant_record(db, QuoteImportBatch, batch_id, principal.organisation_id)
    if batch.status != "preview":
        raise HTTPException(status_code=409, detail="This import preview has already been confirmed.")
    if not body.mappings or not set(body.mappings.values()).issubset(set(batch.columns)):
        raise HTTPException(status_code=422, detail="Mappings must reference source columns in the preview.")
    batch.mappings = body.mappings
    errors = list(batch.errors)
    imported = 0
    for index, row in enumerate(batch.rows, start=2):
        mapped = {target: row.get(source, "") for target, source in body.mappings.items()}
        part = str(mapped.get("part_number", "")).strip()
        if not part:
            errors.append({"row": index, "message": "Part number is required to import a quote record."})
            continue
        price = None
        raw_price = str(mapped.get("recorded_price", "")).replace(",", "").strip()
        if raw_price:
            try:
                price = Decimal(raw_price)
            except InvalidOperation:
                errors.append({"row": index, "message": "Recorded price is not a valid decimal amount."})
                continue
        quantity = None
        raw_quantity = str(mapped.get("quantity", "")).strip()
        if raw_quantity:
            try:
                quantity = int(raw_quantity)
            except ValueError:
                errors.append({"row": index, "message": "Quantity must be a whole number."})
                continue
        db.add(HistoricalQuote(
            organisation_id=principal.organisation_id,
            quote_reference=str(mapped.get("quote_reference", "")).strip() or None,
            quote_date=str(mapped.get("quote_date", "")).strip()[:10] or None,
            customer=str(mapped.get("customer", "")).strip() or None,
            part_number=part,
            description=str(mapped.get("description", "")).strip() or None,
            material=str(mapped.get("material", "")).strip() or None,
            process=str(mapped.get("process", "")).strip() or None,
            quantity=quantity,
            recorded_price=price,
            currency=str(mapped.get("currency", "")).strip().upper()[:3] or None,
            outcome=str(mapped.get("outcome", "")).strip() or None,
            assumptions=str(mapped.get("assumptions", "")).strip() or None,
        ))
        imported += 1
    batch.status = "confirmed"
    batch.errors = errors
    audit(db, principal, "quote_history.imported", "quote_import", batch.id, after={"imported": imported, "errors": len(errors)})
    db.commit()
    return {"id": batch.id, "status": "completed", "imported": imported, "errors": errors}


@router.get("/quote-history")
def search_quote_history(
    search: str = "", page: int = 1, page_size: int = 50,
    db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    offset = pagination(page, page_size)
    stmt = select(HistoricalQuote).where(HistoricalQuote.organisation_id == principal.organisation_id)
    if search:
        terms = [term for term in search.split() if len(term) > 1][:8]
        for term in terms:
            stmt = stmt.where(or_(
                HistoricalQuote.part_number.ilike(f"%{term}%"),
                HistoricalQuote.description.ilike(f"%{term}%"),
                HistoricalQuote.material.ilike(f"%{term}%"),
                HistoricalQuote.quote_reference.ilike(f"%{term}%"),
            ))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(HistoricalQuote.quote_date.desc().nullslast()).offset(offset).limit(page_size)).all()
    return _page([{
        "id": item.id, "name": item.quote_reference or item.part_number,
        "field_name": item.quote_reference, "category": item.customer,
        "part_number": item.part_number, "explanation": item.description,
        "reason": f"{item.material or 'Material not recorded'} · {item.process or 'Process not recorded'}",
        "status": item.outcome or "historical record", "value": item.quote_date,
        "chosen_value": f"{item.recorded_price} {item.currency or ''}".strip() if item.recorded_price is not None else None,
        "quantity": item.quantity, "candidates": [{"value": item.quantity}],
        "recorded_price": str(item.recorded_price) if item.recorded_price is not None else None,
        "currency": item.currency, "assumptions": item.assumptions, "historical_only": True,
    } for item in rows], total, page, page_size)


@router.get("/organisations/current")
def get_current_organisation(principal: Principal = Depends(get_principal)):
    return {
        "id": principal.organisation.id,
        "name": principal.organisation.name,
        "settings": principal.organisation.settings or {},
    }


@router.patch("/organisations/current")
def update_current_organisation(
    body: OrganisationUpdate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    organisation = principal.organisation
    before = {"name": organisation.name, "settings": organisation.settings or {}}
    previous_aliases = (organisation.settings or {}).get("aliases")
    if body.name is not None:
        organisation.name = body.name
    if body.settings is not None:
        existing = dict(organisation.settings or {})
        existing.update(body.settings)
        organisation.settings = existing
    if body.settings is not None and "aliases" in body.settings and body.settings["aliases"] != previous_aliases:
        from app.services.pipeline import _build_conflicts

        rfqs = db.scalars(select(RFQ).where(
            RFQ.organisation_id == organisation.id,
        )).all()
        for rfq in rfqs:
            _build_conflicts(db, rfq)
    audit(
        db, principal, "organisation.updated", "organisation", organisation.id,
        before=before, after={"name": organisation.name, "settings": organisation.settings},
    )
    db.commit()
    db.refresh(organisation)
    return {"id": organisation.id, "name": organisation.name, "settings": organisation.settings}


@router.get("/users")
def list_users(
    page: int = 1, page_size: int = 100,
    db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    offset = pagination(page, page_size)
    stmt = select(User, Membership).join(Membership, Membership.user_id == User.id).where(
        Membership.organisation_id == principal.organisation_id
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(User.full_name).offset(offset).limit(page_size)).all()
    return _page([{
        "id": user.id, "email": user.email, "name": user.full_name, "full_name": user.full_name,
        "role": membership.role, "is_active": user.is_active,
    } for user, membership in rows], total, page, page_size)


@router.post("/users/invitations", status_code=201)
def create_invitation(
    body: UserInvitation, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    if body.role not in VALID_ROLES:
        raise HTTPException(status_code=422, detail="Invalid organisation role.")
    if body.email.lower() == principal.user.email.lower():
        raise HTTPException(status_code=409, detail="You are already a member of this organisation.")
    existing_user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if existing_user and db.scalar(select(Membership.id).where(
        Membership.organisation_id == principal.organisation_id,
        Membership.user_id == existing_user.id,
    )):
        raise HTTPException(status_code=409, detail="This user is already a member of the organisation.")
    token = secrets.token_urlsafe(36)
    invite = Invitation(
        organisation_id=principal.organisation_id,
        email=body.email.lower(),
        role=body.role,
        token_digest=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        created_by=principal.user.id,
    )
    db.add(invite)
    audit(db, principal, "user.invited", "invitation", invite.id, after={"email": invite.email, "role": invite.role})
    db.commit()
    return {
        "id": invite.id, "email": invite.email, "role": invite.role,
        "status": "pending", "expires_at": invite.expires_at,
        "invitation_token": token,
        "message": "No email was sent. Share this one-time token through your approved secure channel.",
    }


@router.post("/auth/accept-invitation")
def accept_invitation(body: AcceptInvitation, db: Session = Depends(get_db)):
    token_hash = hashlib.sha256(body.token.encode()).hexdigest()
    invite = db.scalar(select(Invitation).where(Invitation.token_digest == token_hash))
    if not invite or invite.accepted_at:
        raise HTTPException(status_code=400, detail="Invitation is invalid or has already been used.")
    expiry = invite.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Invitation has expired.")
    user = db.scalar(select(User).where(func.lower(User.email) == invite.email.lower()))
    if user:
        raise HTTPException(status_code=409, detail="An account already uses this email; ask an administrator to resolve it.")
    user = User(email=invite.email, full_name=body.full_name, password_hash=hash_password(body.password), is_active=True)
    db.add(user)
    db.flush()
    db.add(Membership(organisation_id=invite.organisation_id, user_id=user.id, role=invite.role))
    invite.accepted_at = datetime.now(timezone.utc)
    event = AuditEvent(
        organisation_id=invite.organisation_id,
        actor_id=user.id,
        action="invitation.accepted",
        target_type="invitation",
        target_id=invite.id,
    )
    db.add(event)
    db.commit()
    return {"access_token": issue_token(user.id, user.token_version), "token_type": "bearer"}


@router.patch("/users/{user_id}/role")
def change_user_role(
    user_id: str, body: RoleUpdate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*MANAGER_ROLES)),
):
    if body.role not in VALID_ROLES:
        raise HTTPException(status_code=422, detail="Invalid organisation role.")
    target_membership = db.scalar(select(Membership).where(
        Membership.organisation_id == principal.organisation_id,
        Membership.user_id == user_id,
    ))
    if not target_membership:
        raise HTTPException(status_code=404, detail="Organisation member not found.")
    if target_membership.role in MANAGER_ROLES and body.role not in MANAGER_ROLES:
        managers = db.scalars(select(Membership).where(
            Membership.organisation_id == principal.organisation_id,
            Membership.role.in_(MANAGER_ROLES),
        )).all()
        if len(managers) < 2:
            raise HTTPException(status_code=409, detail="The organisation must retain at least one administrator or manager.")
    before = {"role": target_membership.role}
    target_membership.role = body.role
    audit(db, principal, "user.role_changed", "user", user_id, before=before, after={"role": body.role})
    db.commit()
    return {"id": user_id, "role": body.role}


@router.get("/audit/events")
def list_audit_events(
    page: int = 1, page_size: int = 50, limit: int | None = None,
    db: Session = Depends(get_db), principal: Principal = Depends(get_principal),
):
    size = min(limit, 200) if limit else page_size
    offset = pagination(page, size)
    stmt = select(AuditEvent).where(AuditEvent.organisation_id == principal.organisation_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    events = db.scalars(stmt.order_by(AuditEvent.created_at.desc()).offset(offset).limit(size)).all()
    return _page(_audit_rows(events, db), total, page, size)


@router.get("/rfqs/{rfq_id}/audit")
def list_rfq_audit(rfq_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    tenant_record(db, RFQ, rfq_id, principal.organisation_id)
    events = db.scalars(select(AuditEvent).where(
        AuditEvent.organisation_id == principal.organisation_id,
        AuditEvent.target_id == rfq_id,
    ).order_by(AuditEvent.created_at.desc())).all()
    return _audit_rows(events, db)


@router.get("/notifications")
def list_notifications(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rows = db.scalars(select(Notification).where(
        Notification.organisation_id == principal.organisation_id,
        or_(Notification.user_id.is_(None), Notification.user_id == principal.user.id),
    ).order_by(Notification.created_at.desc()).limit(100)).all()
    return [{
        "id": item.id, "title": item.title, "message": item.message,
        "read": item.read, "created_at": item.created_at,
    } for item in rows]


@router.get("/notifications/unread-count")
def unread_notifications(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    count = db.scalar(select(func.count(Notification.id)).where(
        Notification.organisation_id == principal.organisation_id,
        or_(Notification.user_id.is_(None), Notification.user_id == principal.user.id),
        Notification.read.is_(False),
    )) or 0
    return {"unread_count": count}


@router.post("/exports", status_code=202)
def create_export(
    body: ExportCreate, db: Session = Depends(get_db),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
):
    if body.format not in {"xlsx", "pdf"}:
        raise HTTPException(status_code=422, detail="Export format must be xlsx or pdf.")
    if body.rfq_ids:
        valid = db.scalars(select(RFQ.id).where(
            RFQ.organisation_id == principal.organisation_id, RFQ.id.in_(body.rfq_ids)
        )).all()
        if set(valid) != set(body.rfq_ids):
            raise HTTPException(status_code=404, detail="One or more selected RFQs were not found.")
    job = ExportJob(
        organisation_id=principal.organisation_id,
        requested_by=principal.user.id,
        rfq_ids=body.rfq_ids,
        format=body.format,
        include_unresolved=body.include_unresolved,
        status="queued",
    )
    db.add(job)
    db.flush()
    audit(db, principal, "export.queued", "export", job.id, after={"format": job.format, "rfq_ids": job.rfq_ids})
    db.commit()
    from app.services.exports import enqueue_export

    enqueue_export(job.id)
    return {"id": job.id, "format": job.format, "status": job.status, "created_at": job.created_at}


@router.get("/exports")
def list_exports(db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    rows = db.scalars(select(ExportJob).where(
        ExportJob.organisation_id == principal.organisation_id
    ).order_by(ExportJob.created_at.desc()).limit(100)).all()
    return _page([{
        "id": item.id, "format": item.format, "status": item.status, "error": item.error,
        "include_unresolved": item.include_unresolved,
        "filename": f"rfq-handoff-{item.id}.{item.format}",
        "download_url": f"/api/v1/exports/{item.id}/download" if item.status == "completed" else None,
        "created_at": item.created_at,
    } for item in rows], len(rows), 1, max(len(rows), 20))


@router.get("/exports/{export_id}")
def get_export(export_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    item = tenant_record(db, ExportJob, export_id, principal.organisation_id)
    return {
        "id": item.id, "format": item.format, "status": item.status, "error": item.error,
        "created_at": item.created_at,
        "download_url": f"/api/v1/exports/{item.id}/download" if item.status == "completed" else None,
    }


@router.get("/exports/{export_id}/download")
def download_export(export_id: str, db: Session = Depends(get_db), principal: Principal = Depends(get_principal)):
    item = tenant_record(db, ExportJob, export_id, principal.organisation_id)
    if item.status != "completed" or not item.storage_key:
        raise HTTPException(status_code=409, detail="Export is not ready for download.")
    path = (get_settings().storage_path / item.storage_key).resolve()
    if get_settings().storage_path.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Export file is unavailable.")
    return FileResponse(path, filename=f"rfq-handoff-{item.id}.{item.format}")

