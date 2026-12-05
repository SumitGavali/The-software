import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.database import Base, build_engine
from app.main import app
from app.models import Customer, Membership, Organisation, User
from app.security import hash_password, issue_token


@pytest.fixture
def test_context(tmp_path, monkeypatch):
    settings = get_settings()
    settings.secret_key = "test-secret-key-with-at-least-thirty-two-characters"
    settings.storage_path = tmp_path / "storage"
    settings.storage_path.mkdir(parents=True)
    test_engine = build_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(test_engine)
    factory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)

    import app.api as api_module
    import app.services.pipeline as pipeline_module
    import app.services.exports as export_module

    original_session_local = api_module.SessionLocal if hasattr(api_module, "SessionLocal") else None
    monkeypatch.setattr(pipeline_module, "SessionLocal", factory)
    monkeypatch.setattr(export_module, "SessionLocal", factory)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    from app.database import get_db

    app.dependency_overrides[get_db] = override_db
    db = factory()
    organisation = Organisation(name="Test Manufacturing")
    user = User(email="admin@example.com", full_name="Test Admin", password_hash=hash_password("test-password-123"))
    db.add_all([organisation, user])
    db.flush()
    db.add(Membership(organisation_id=organisation.id, user_id=user.id, role="org_admin"))
    customer = Customer(organisation_id=organisation.id, name="Example Customer")
    db.add(customer)
    db.commit()
    token = issue_token(user.id, user.token_version, organisation.id)
    context = {
        "client": TestClient(app),
        "factory": factory,
        "organisation": organisation,
        "user": user,
        "customer": customer,
        "token": token,
        "headers": {"Authorization": f"Bearer {token}"},
        "tmp_path": tmp_path,
    }
    db.close()
    yield context
    app.dependency_overrides.clear()
    test_engine.dispose()


def pytest_configure():
    pytest.test_context_marker = True
