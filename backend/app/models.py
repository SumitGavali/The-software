from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def new_id() -> str:
    return str(uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class Organisation(TimestampMixin, Base):
    __tablename__ = "organisations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    settings: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    google_subject: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Membership(TimestampMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("organisation_id", "user_id", name="uq_membership_org_user"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(32), default="estimator", nullable=False)


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))


class Customer(TimestampMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (UniqueConstraint("organisation_id", "name", name="uq_customer_org_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str | None] = mapped_column(String(80))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)


class RFQ(TimestampMixin, Base):
    __tablename__ = "rfqs"
    __table_args__ = (
        Index("ix_rfq_org_status_due", "organisation_id", "lifecycle_status", "due_date"),
        UniqueConstraint("organisation_id", "customer_rfq_reference", name="uq_rfq_org_customer_ref"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_rfq_reference: Mapped[str] = mapped_column(String(160), nullable=False)
    received_date: Mapped[str] = mapped_column(String(10), nullable=False)
    due_date: Mapped[str | None] = mapped_column(String(10))
    process: Mapped[str] = mapped_column(String(60), nullable=False)
    priority: Mapped[str] = mapped_column(String(24), default="normal", nullable=False)
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    lifecycle_status: Mapped[str] = mapped_column(String(40), default="draft", nullable=False)
    processing_status: Mapped[str] = mapped_column(String(40), default="idle", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    customer: Mapped[Customer] = relationship()
    owner: Mapped[User | None] = relationship()
    parts: Mapped[list[Part]] = relationship(back_populates="rfq", cascade="all, delete-orphan")


class Part(TimestampMixin, Base):
    __tablename__ = "parts"
    __table_args__ = (Index("ix_parts_org_rfq", "organisation_id", "rfq_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_number: Mapped[str | None] = mapped_column(String(160))
    drawing_number: Mapped[str | None] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[str | None] = mapped_column(String(80))
    rfq: Mapped[RFQ] = relationship(back_populates="parts")


class PartRevision(TimestampMixin, Base):
    __tablename__ = "part_revisions"
    __table_args__ = (UniqueConstraint("organisation_id", "part_id", "document_id", name="uq_part_revision_doc"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_id: Mapped[str] = mapped_column(ForeignKey("parts.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id"), index=True)
    revision_label: Mapped[str | None] = mapped_column(String(80))
    revision_namespace: Mapped[str] = mapped_column(String(40), default="drawing", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="current", nullable=False)
    superseded_by_revision: Mapped[str | None] = mapped_column(String(80))
    supersession_evidence_id: Mapped[str | None] = mapped_column(ForeignKey("evidence_references.id"))


class RevisionSupersession(Base):
    __tablename__ = "revision_supersessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_id: Mapped[str] = mapped_column(ForeignKey("parts.id"), index=True)
    revision_namespace: Mapped[str] = mapped_column(String(40), nullable=False)
    from_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    to_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence_references.id"), index=True)


class SourceDocument(TimestampMixin, Base):
    __tablename__ = "source_documents"
    __table_args__ = (UniqueConstraint("organisation_id", "sha256", "rfq_id", name="uq_document_org_hash_rfq"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(160), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    processing_status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    extraction_warning: Mapped[str | None] = mapped_column(Text)
    parent_document_id: Mapped[str | None] = mapped_column(ForeignKey("source_documents.id"), index=True)
    attachment_report: Mapped[list] = mapped_column(JSON, default=list, nullable=False)


class DocumentPage(Base):
    __tablename__ = "document_pages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id"), index=True)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    method: Mapped[str] = mapped_column(String(40), default="text", nullable=False)
    warning: Mapped[str | None] = mapped_column(Text)


class ProcessingJob(TimestampMixin, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (Index("ix_jobs_org_status_created", "organisation_id", "status", "created_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("source_documents.id"))
    job_type: Mapped[str] = mapped_column(String(40), default="ingest", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


class EvidenceReference(Base):
    __tablename__ = "evidence_references"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id"), index=True)
    page: Mapped[int | None] = mapped_column(Integer)
    sheet: Mapped[str | None] = mapped_column(String(120))
    cell: Mapped[str | None] = mapped_column(String(120))
    bbox: Mapped[list | None] = mapped_column(JSON)
    excerpt: Mapped[str | None] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(40), default="text", nullable=False)
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))


class ExtractedField(TimestampMixin, Base):
    __tablename__ = "extracted_fields"
    __table_args__ = (Index("ix_fields_org_rfq_key", "organisation_id", "rfq_id", "field_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_id: Mapped[str | None] = mapped_column(ForeignKey("parts.id"))
    field_scope: Mapped[str] = mapped_column(String(24), default="needs_review", nullable=False)
    association_status: Mapped[str] = mapped_column(String(24), default="needs_review", nullable=False)
    field_name: Mapped[str] = mapped_column(String(100), nullable=False)
    revision_namespace: Mapped[str | None] = mapped_column(String(40))
    revision_label: Mapped[str | None] = mapped_column(String(80))
    raw_value: Mapped[str | None] = mapped_column(Text)
    normalised_value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))
    status: Mapped[str] = mapped_column(String(32), default="unconfirmed", nullable=False)
    candidate_group: Mapped[str | None] = mapped_column(String(255), nullable=True)
    evidence_id: Mapped[str | None] = mapped_column(ForeignKey("evidence_references.id"))
    evidence: Mapped[EvidenceReference | None] = relationship()
    review_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class ReviewDecision(Base):
    __tablename__ = "review_decisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    target_type: Mapped[str] = mapped_column(String(50), nullable=False)
    target_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ChecklistTemplate(TimestampMixin, Base):
    __tablename__ = "checklist_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    process: Mapped[str] = mapped_column(String(60), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ChecklistItem(TimestampMixin, Base):
    __tablename__ = "checklist_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    template_id: Mapped[str] = mapped_column(ForeignKey("checklist_templates.id"), index=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    field_name: Mapped[str | None] = mapped_column(String(100))
    requirement: Mapped[str] = mapped_column(String(24), default="required", nullable=False)
    condition: Mapped[str | None] = mapped_column(String(500))
    severity: Mapped[str] = mapped_column(String(24), default="warning", nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class GapFinding(TimestampMixin, Base):
    __tablename__ = "gap_findings"
    __table_args__ = (UniqueConstraint("organisation_id", "rfq_id", "item_id", "part_id", name="uq_gap_rfq_item_part"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_id: Mapped[str | None] = mapped_column(ForeignKey("parts.id"))
    field_scope: Mapped[str] = mapped_column(String(24), default="part", nullable=False)
    item_id: Mapped[str | None] = mapped_column(ForeignKey("checklist_items.id"))
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    requirement: Mapped[str] = mapped_column(String(24), default="required", nullable=False)
    severity: Mapped[str] = mapped_column(String(24), default="warning", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="open", nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text)
    evidence_id: Mapped[str | None] = mapped_column(ForeignKey("evidence_references.id"))
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    resolved_value: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class ConflictFinding(TimestampMixin, Base):
    __tablename__ = "conflict_findings"
    __table_args__ = (Index("ix_conflicts_org_rfq_status", "organisation_id", "rfq_id", "status"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_id: Mapped[str | None] = mapped_column(ForeignKey("parts.id"), index=True)
    field_scope: Mapped[str] = mapped_column(String(24), default="rfq", nullable=False)
    field_name: Mapped[str] = mapped_column(String(100), nullable=False)
    revision_namespace: Mapped[str | None] = mapped_column(String(40))
    revision_label: Mapped[str | None] = mapped_column(String(80))
    candidates: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    severity: Mapped[str] = mapped_column(String(24), default="warning", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="open", nullable=False)
    chosen_value: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class CostDriverRule(TimestampMixin, Base):
    __tablename__ = "cost_driver_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    pattern: Mapped[str] = mapped_column(String(500), nullable=False)
    severity: Mapped[str] = mapped_column(String(24), default="warning", nullable=False)
    process: Mapped[str | None] = mapped_column(String(60))
    caveat_template: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class CostDriverFlag(TimestampMixin, Base):
    __tablename__ = "cost_driver_flags"
    __table_args__ = (Index(
        "ix_flags_scope", "organisation_id", "rfq_id", "part_id", "rule_id",
        "requirement_key", "revision_namespace", "revision_label"
    ),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_id: Mapped[str | None] = mapped_column(ForeignKey("parts.id"), index=True)
    rule_id: Mapped[str | None] = mapped_column(ForeignKey("cost_driver_rules.id"))
    requirement_key: Mapped[str] = mapped_column(String(180), default="", nullable=False)
    revision_namespace: Mapped[str | None] = mapped_column(String(40))
    revision_label: Mapped[str | None] = mapped_column(String(80))
    duplicate_of_id: Mapped[str | None] = mapped_column(ForeignKey("cost_driver_flags.id"))
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    severity: Mapped[str] = mapped_column(String(24), default="warning", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="needs_review", nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text)
    evidence_id: Mapped[str | None] = mapped_column(ForeignKey("evidence_references.id"))
    caveat: Mapped[str | None] = mapped_column(Text)
    stale: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class CostDriverFlagEvidence(Base):
    __tablename__ = "cost_driver_flag_evidence"
    __table_args__ = (UniqueConstraint("organisation_id", "flag_id", "evidence_id", name="uq_flag_evidence"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    flag_id: Mapped[str] = mapped_column(ForeignKey("cost_driver_flags.id"), index=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence_references.id"), index=True)


class HistoricalQuote(TimestampMixin, Base):
    __tablename__ = "historical_quotes"
    __table_args__ = (Index("ix_quote_history_org_part", "organisation_id", "part_number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    quote_reference: Mapped[str | None] = mapped_column(String(160))
    quote_date: Mapped[str | None] = mapped_column(String(10))
    customer: Mapped[str | None] = mapped_column(String(200))
    part_number: Mapped[str | None] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)
    material: Mapped[str | None] = mapped_column(String(160))
    process: Mapped[str | None] = mapped_column(String(80))
    quantity: Mapped[int | None] = mapped_column(Integer)
    recorded_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    outcome: Mapped[str | None] = mapped_column(String(80))
    assumptions: Mapped[str | None] = mapped_column(Text)
    source_document_id: Mapped[str | None] = mapped_column(ForeignKey("source_documents.id"))


class SimilarityMatch(Base):
    __tablename__ = "similarity_matches"
    __table_args__ = (UniqueConstraint("organisation_id", "rfq_id", "quote_id", name="uq_similarity_rfq_quote"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    quote_id: Mapped[str] = mapped_column(ForeignKey("historical_quotes.id"), index=True)
    score: Mapped[Decimal] = mapped_column(Numeric(6, 5), nullable=False)
    reasons: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class QuoteImportBatch(TimestampMixin, Base):
    __tablename__ = "quote_import_batches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    columns: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    rows: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    errors: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    mappings: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="preview", nullable=False)


class RevisionComparison(TimestampMixin, Base):
    __tablename__ = "revision_comparisons"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    part_id: Mapped[str | None] = mapped_column(ForeignKey("parts.id"), index=True)
    from_document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id"))
    to_document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id"))
    from_revision_label: Mapped[str | None] = mapped_column(String(80))
    to_revision_label: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    warning: Mapped[str | None] = mapped_column(Text)
    report_key: Mapped[str | None] = mapped_column(String(500))
    changes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)


class RevisionChangeItem(Base):
    __tablename__ = "revision_change_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    comparison_id: Mapped[str] = mapped_column(ForeignKey("revision_comparisons.id"), index=True)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("source_documents.id"))
    change_type: Mapped[str] = mapped_column(String(40), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    affected_fields: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list | None] = mapped_column(JSON)
    excerpt: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))


class ClarificationDraft(TimestampMixin, Base):
    __tablename__ = "clarification_drafts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), unique=True, index=True)
    subject: Mapped[str | None] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_org_created", "organisation_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str] = mapped_column(String(80), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(36))
    reason: Mapped[str | None] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ExportJob(TimestampMixin, Base):
    __tablename__ = "export_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    rfq_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    format: Mapped[str] = mapped_column(String(12), nullable=False)
    include_unresolved: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(500))
    error: Mapped[str | None] = mapped_column(Text)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
