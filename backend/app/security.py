import base64
import hashlib
import hmac
import json
import secrets
import time

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import Membership, Organisation, User

bearer = HTTPBearer(auto_error=False)
VALID_ROLES = {"org_admin", "manager", "estimator", "sales_coordinator", "viewer"}
WRITE_ROLES = {"org_admin", "manager", "estimator", "sales_coordinator"}
MANAGER_ROLES = {"org_admin", "manager"}


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError("Password must contain at least 10 characters.")
    salt = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return f"pbkdf2_sha256$310000${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(derived).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, expected = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        derived = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), base64.urlsafe_b64decode(salt), int(rounds)
        )
        return hmac.compare_digest(base64.urlsafe_b64encode(derived).decode(), expected)
    except (ValueError, TypeError):
        return False


def issue_token(user_id: str, token_version: int = 0, organisation_id: str | None = None) -> str:
    now = int(time.time())
    payload = {"sub": user_id, "ver": token_version, "iat": now, "exp": now + get_settings().access_token_minutes * 60}
    if organisation_id:
        payload["org"] = organisation_id
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(b"=")
    signature = hmac.new(get_settings().secret_key.encode(), encoded, hashlib.sha256).digest()
    return f"{encoded.decode()}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"


def decode_token(token: str) -> tuple[str, int, str | None]:
    try:
        encoded, signature = token.split(".", 1)
        expected = hmac.new(get_settings().secret_key.encode(), encoded.encode(), hashlib.sha256).digest()
        supplied = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        if not hmac.compare_digest(expected, supplied):
            raise ValueError("Invalid signature")
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if int(payload["exp"]) < int(time.time()):
            raise ValueError("Expired token")
        return str(payload["sub"]), int(payload.get("ver", 0)), payload.get("org")
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session.")


class Principal:
    def __init__(self, user: User, membership: Membership, organisation: Organisation):
        self.user = user
        self.membership = membership
        self.organisation = organisation
        self.organisation_id = membership.organisation_id
        self.role = membership.role


def get_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> Principal:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    user_id, token_version, organisation_id = decode_token(credentials.credentials)
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User is inactive or no longer exists.")
    if user.token_version != token_version:
        raise HTTPException(status_code=401, detail="Session has been revoked.")
    memberships = select(Membership).where(Membership.user_id == user.id)
    if organisation_id:
        memberships = memberships.where(Membership.organisation_id == organisation_id)
    else:
        memberships = memberships.order_by(Membership.created_at)
    membership = db.scalar(memberships)
    if not membership:
        raise HTTPException(status_code=403, detail="No organisation membership is assigned.")
    organisation = db.get(Organisation, membership.organisation_id)
    if not organisation:
        raise HTTPException(status_code=403, detail="Organisation membership is invalid.")
    return Principal(user, membership, organisation)


def require_roles(*roles: str):
    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if principal.role not in roles:
            raise HTTPException(status_code=403, detail="Your role cannot perform this action.")
        return principal

    return dependency
