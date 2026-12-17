
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from backend.users.ip_rate_limit_models import IPRateLimitAttempt
from typing import cast
from sqlalchemy.engine import CursorResult

RATE_LIMITS = {
    "register": {
        "max_attempts": 5,
        "window_minutes": 15,
    },
    "resend-verification": {
        "max_attempts": 10,
        "window_minutes": 15,
    },
        "login": {
        "max_attempts": 20,
        "window_minutes": 15,
    },
}


def _lock_key(ip_address: str, endpoint: str) -> int:
    """
    Generate a stable signed 64-bit PostgreSQL advisory lock key.
    Python's built-in hash() is intentionally not used because
    it is randomized between processes.
    """
    value = f"{ip_address}:{endpoint}".encode("utf-8")
    digest = sha256(value).digest()

    return int.from_bytes(
        digest[:8],
        byteorder="big",
        signed=True,
    )


def check_ip_rate_limit(
    db: Session,
    ip_address: str,
    endpoint: str,
) -> tuple[bool, int]:
    """
    Atomically check and record an IP-based request attempt.

    Returns:
        (allowed, retry_after_seconds)

    The caller must commit the transaction when allowed.
    The caller must rollback when blocked.
    """
    if endpoint not in RATE_LIMITS:
        raise ValueError(f"Unknown rate-limit endpoint: {endpoint}")

    if not ip_address:
        raise ValueError("IP address is required")

    config = RATE_LIMITS[endpoint]
    max_attempts = config["max_attempts"]
    window = timedelta(minutes=config["window_minutes"])

    now = datetime.now(timezone.utc)
    cutoff = now - window

    lock_key = _lock_key(ip_address, endpoint)

    # Serialize requests from the same IP for the same endpoint.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": lock_key},
    )

    # Remove expired records for this IP and endpoint.
    db.execute(
        delete(IPRateLimitAttempt).where(
            IPRateLimitAttempt.ip_address == ip_address,
            IPRateLimitAttempt.endpoint == endpoint,
            IPRateLimitAttempt.attempted_at < cutoff,
        )
    )

    attempts = db.scalars(
        select(IPRateLimitAttempt)
        .where(
            IPRateLimitAttempt.ip_address == ip_address,
            IPRateLimitAttempt.endpoint == endpoint,
            IPRateLimitAttempt.attempted_at >= cutoff,
        )
        .order_by(IPRateLimitAttempt.attempted_at.asc())
    ).all()

    if len(attempts) >= max_attempts:
        oldest_attempt = attempts[0].attempted_at

        if oldest_attempt.tzinfo is None:
            oldest_attempt = oldest_attempt.replace(
                tzinfo=timezone.utc
            )

        retry_after = max(
            1,
            int((oldest_attempt + window - now).total_seconds()) + 1,
        )

        return False, retry_after

    db.add(
        IPRateLimitAttempt(
            ip_address=ip_address,
            endpoint=endpoint,
            attempted_at=now,
        )
    )

    db.flush()

    return True, 0



def cleanup_expired_ip_attempts(
    db: Session,
    now: datetime | None = None,
) -> int:
    """
    Delete IP rate-limit attempts older than the longest
    configured rate-limit window.

    Returns:
        Number of deleted records.

    The caller is responsible for committing the transaction.
    """
    if now is None:
        now = datetime.now(timezone.utc)

    longest_window_minutes = max(
        config["window_minutes"]
        for config in RATE_LIMITS.values()
    )

    cutoff = now - timedelta(minutes=longest_window_minutes)

    result = cast(
        CursorResult,
        db.execute(
            delete(IPRateLimitAttempt).where(
                IPRateLimitAttempt.attempted_at < cutoff
            )
        ),
    )

    return result.rowcount or 0
