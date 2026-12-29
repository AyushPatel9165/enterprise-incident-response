"""Password hashing, opaque SQLite sessions, and password reset tokens (stdlib only)."""
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

SESSION_COOKIE = "eir_session"
SESSION_TTL_DAYS = 7
RESET_TTL_MINUTES = 30
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def future_iso(**kwargs) -> str:
    return _utc(now_utc() + timedelta(**kwargs))


def is_expired(iso_timestamp: str) -> bool:
    try:
        return datetime.fromisoformat(iso_timestamp) <= now_utc()
    except ValueError:
        return True


def normalize_email(email: str) -> str:
    return email.strip().lower()


def valid_email(email: str) -> bool:
    value = normalize_email(email)
    return 3 <= len(value) <= 254 and bool(EMAIL_RE.match(value))


def password_issues(password: str) -> list[str]:
    issues = []
    if len(password) < 12:
        issues.append("at least 12 characters")
    if not any(ch.isupper() for ch in password) or not any(ch.islower() for ch in password):
        issues.append("upper and lowercase letters")
    if not any(ch.isdigit() for ch in password):
        issues.append("at least 1 number")
    if not any(not ch.isalnum() for ch in password):
        issues.append("at least 1 special character")
    return issues


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, expected)


def new_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hex_hash); only the hash is saved in SQLite."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_https(request) -> bool:
    from app import security

    client_host = request.client.host if request.client and request.client.host else None
    return security.is_verified_https(request.headers, request.url.scheme, client_host)
