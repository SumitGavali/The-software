from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database import Base, build_engine, get_db
from app.main import app
from app.models import Membership, Organisation, User
from app.security import hash_password, issue_token


def test_cross_tenant_records_are_hidden_and_viewer_cannot_write(test_context):
    client = test_context["client"]
    response = client.post(
        "/api/v1/customers",
        headers=test_context["headers"],
        json={"name": "Scoped Customer"},
    )
    assert response.status_code == 201
    customer_id = response.json()["id"]

    db = test_context["factory"]()
    other_org = Organisation(name="Other Organisation")
    other_user = User(
        email="other@example.org",
        full_name="Other User",
        password_hash=hash_password("another-password-123"),
    )
    db.add_all([other_org, other_user])
    db.flush()
    db.add(Membership(organisation_id=other_org.id, user_id=other_user.id, role="org_admin"))
    viewer = User(
        email="viewer@example.net",
        full_name="Read Only",
        password_hash=hash_password("viewer-password-123"),
    )
    db.add(viewer)
    db.flush()
    db.add(Membership(organisation_id=test_context["organisation"].id, user_id=viewer.id, role="viewer"))
    db.commit()
    other_token = issue_token(other_user.id, other_user.token_version, other_org.id)
    viewer_token = issue_token(viewer.id, viewer.token_version, test_context["organisation"].id)
    db.close()

    assert client.get(
        f"/api/v1/customers/{customer_id}",
        headers={"Authorization": f"Bearer {other_token}"},
    ).status_code == 404
    denied = client.post(
        "/api/v1/customers",
        headers={"Authorization": f"Bearer {viewer_token}"},
        json={"name": "Forbidden"},
    )
    assert denied.status_code == 403


def test_logout_revokes_existing_access_token(test_context):
    client = test_context["client"]
    headers = test_context["headers"]
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_file_validation_rejects_bad_pdf_and_unsupported_archives(test_context):
    client = test_context["client"]
    headers = test_context["headers"]
    rfq = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={
            "customer_id": test_context["customer"].id,
            "customer_rfq_reference": "FILE-1",
            "received_date": "2026-12-01",
            "process": "sheet_metal",
        },
    ).json()
    bad_pdf = client.post(
        f"/api/v1/rfqs/{rfq['id']}/documents",
        headers=headers,
        files={"files": ("unsafe.pdf", b"not a pdf", "application/pdf")},
    )
    assert bad_pdf.status_code == 415
    unsupported = client.post(
        f"/api/v1/rfqs/{rfq['id']}/documents",
        headers=headers,
        files={"files": ("program.exe", b"binary", "application/octet-stream")},
    )
    assert unsupported.status_code == 415


def test_authentication_and_health_routes(test_context):
    client = test_context["client"]
    assert client.get("/api/v1/health").json() == {"status": "ok"}
    assert client.get("/api/v1/health/ready").json() == {
        "status": "ready",
        "database": "connected",
    }
    login = client.post("/api/v1/auth/login", json={"email": "admin@example.com", "password": "test-password-123"})
    assert login.status_code == 200, login.text
    assert login.json()["access_token"]
    assert client.post("/api/v1/auth/login", json={"email": "admin@example.com", "password": "wrong-password"}).status_code == 401


def test_readiness_rejects_unmigrated_database(test_context, tmp_path, monkeypatch):
    empty_engine = build_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    empty_factory = sessionmaker(bind=empty_engine)

    def override_db():
        db = empty_factory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setitem(test_context["client"].app.dependency_overrides, get_db, override_db)
    try:
        response = test_context["client"].get("/api/v1/health/ready")
    finally:
        empty_engine.dispose()

    assert response.status_code == 503


def test_self_service_registration_creates_admin_and_returns_access_token(test_context):
    client = test_context["client"]
    response = client.post(
        "/api/v1/auth/register",
        json={
            "organisation_name": "New Fabrication Shop",
            "full_name": "New Owner",
            "email": "owner@example.net",
            "password": "a-unique-password-123",
        },
    )

    assert response.status_code == 201, response.text
    token = response.json()["access_token"]
    profile = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert profile.status_code == 200
    assert profile.json()["email"] == "owner@example.net"
    assert profile.json()["organisation"]["name"] == "New Fabrication Shop"
    assert profile.json()["role"] == "org_admin"


def test_google_signup_creates_organisation_then_signs_in_existing_account(test_context, monkeypatch):
    import app.api as api_module
    from app.config import get_settings

    get_settings().google_client_id = "test-google-client-id"
    claims = {
        "email": "google-owner@example.net",
        "email_verified": True,
        "sub": "google-subject-123",
        "name": "Google Owner",
    }
    monkeypatch.setattr(api_module.id_token, "verify_oauth2_token", lambda *_args: claims)
    client = test_context["client"]

    missing_org = client.post(
        "/api/v1/auth/google",
        json={"credential": "test-google-id-token-value"},
    )
    assert missing_org.status_code == 422

    signup = client.post(
        "/api/v1/auth/google",
        json={"credential": "test-google-id-token-value", "organisation_name": "Google Shop"},
    )
    assert signup.status_code == 200, signup.text
    token = signup.json()["access_token"]
    profile = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert profile.status_code == 200
    assert profile.json()["organisation"]["name"] == "Google Shop"

    login = client.post(
        "/api/v1/auth/google",
        json={"credential": "test-google-id-token-value"},
    )
    assert login.status_code == 200, login.text
    assert login.json()["access_token"]


def test_google_auth_rejects_unverified_email(test_context, monkeypatch):
    import app.api as api_module
    from app.config import get_settings

    get_settings().google_client_id = "test-google-client-id"
    monkeypatch.setattr(api_module.id_token, "verify_oauth2_token", lambda *_args: {
        "email": "unverified@example.net",
        "email_verified": False,
        "sub": "unverified-subject",
    })
    response = test_context["client"].post(
        "/api/v1/auth/google",
        json={"credential": "test-google-id-token-value", "organisation_name": "Test Shop"},
    )

    assert response.status_code == 401
