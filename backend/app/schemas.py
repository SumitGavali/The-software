from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class LoginRequest(APIModel):
    email: EmailStr
    password: str


class CustomerCreate(APIModel):
    name: str = Field(min_length=1, max_length=200)
    code: str | None = None
    email: EmailStr | None = None
    phone: str | None = None
    notes: str | None = None


class CustomerUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = None
    email: EmailStr | None = None
    phone: str | None = None
    notes: str | None = None


class RFQCreate(APIModel):
    customer_id: str
    customer_rfq_reference: str = Field(min_length=1, max_length=160)
    received_date: date
    due_date: date | None = None
    process: str = Field(min_length=1, max_length=60)
    priority: str = "normal"
    owner_id: str | None = None
    notes: str | None = None

    @field_validator("due_date", "owner_id", mode="before")
    @classmethod
    def blank_optional_values_are_none(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def dates_valid(self):
        if self.due_date and self.due_date < self.received_date:
            raise ValueError("Due date cannot be before received date.")
        if self.priority not in {"normal", "high", "urgent"}:
            raise ValueError("Priority must be normal, high, or urgent.")
        return self


class RFQUpdate(APIModel):
    customer_id: str | None = None
    customer_rfq_reference: str | None = Field(default=None, min_length=1, max_length=160)
    received_date: date | None = None
    due_date: date | None = None
    process: str | None = None
    priority: str | None = None
    owner_id: str | None = None
    notes: str | None = None

    @field_validator("due_date", "owner_id", mode="before")
    @classmethod
    def blank_optional_values_are_none(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


class DecisionRequest(APIModel):
    action: str
    value: str | None = None
    chosen_value: str | None = None
    reason: str | None = None
    caveat: str | None = None
    expected_version: int | None = None


class NotApplicableRequest(APIModel):
    reason: str = Field(min_length=3, max_length=1000)


class ChecklistCreate(APIModel):
    name: str = Field(min_length=1, max_length=180)
    process: str = Field(min_length=1, max_length=60)
    items: list[dict] = Field(default_factory=list)


class ChecklistItemCreate(APIModel):
    name: str = Field(min_length=1, max_length=180)
    field_name: str | None = None
    requirement: str = "required"
    condition: str | None = None
    severity: str = "warning"
    explanation: str | None = None


class RuleCreate(APIModel):
    name: str = Field(min_length=1, max_length=180)
    category: str = Field(min_length=1, max_length=50)
    pattern: str = Field(min_length=1, max_length=500)
    severity: str = "warning"
    process: str | None = None
    caveat_template: str | None = None
    enabled: bool = True


class RevisionCompareRequest(APIModel):
    from_revision_id: str
    to_revision_id: str


class RevisionDesignationRequest(APIModel):
    reason: str = Field(min_length=3, max_length=1000)


class ExportCreate(APIModel):
    format: str
    include_unresolved: bool = True
    rfq_ids: list[str] = Field(default_factory=list)


class QuoteImportConfirm(APIModel):
    mappings: dict[str, str]


class OrganisationUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    settings: dict | None = None


class UserInvitation(APIModel):
    email: EmailStr
    role: str


class AcceptInvitation(APIModel):
    token: str = Field(min_length=20, max_length=500)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=10, max_length=200)


class OrganisationRegister(APIModel):
    organisation_name: str = Field(min_length=2, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)


class GoogleAuthRequest(APIModel):
    credential: str = Field(min_length=20, max_length=10000)
    organisation_name: str | None = Field(default=None, min_length=2, max_length=200)


class RoleUpdate(APIModel):
    role: str


class QuoteImportPreview(APIModel):
    id: str
    columns: list[str]
    rows: list[dict]
    errors: list[dict]
    mappings: dict[str, str]
    total_rows: int


class Money(BaseModel):
    amount: Decimal | None
    currency: str | None
