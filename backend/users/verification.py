import hashlib
import secrets
from datetime import datetime, timedelta, timezone

VERIFICATION_TOKEN_EXPIRE_HOURS = 24


def generate_verification_token() -> tuple[str, str, datetime]:
    """
    Generate a secure verification token.

    Returns:
        raw_token: Token sent to the user's email.
        token_hash: SHA-256 hash stored in the database.
        expires_at: Token expiration timestamp.
    """
    raw_token = secrets.token_urlsafe(32)

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    expires_at = datetime.now(timezone.utc) + timedelta(
        hours=VERIFICATION_TOKEN_EXPIRE_HOURS
    )

    return raw_token, token_hash, expires_at


def hash_verification_token(raw_token: str) -> str:
    """Hash a raw verification token for database lookup."""
    return hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()