from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from backend.users.login_rate_limit_models import LoginRateLimitAttempt


LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_MINUTES = 15


def hash_email(email: str) -> str:
    normalized_email = email.strip().lower()
    return sha256(normalized_email.encode("utf-8")).hexdigest()


def _lock_key(email_hash: str) -> int:
    digest = sha256(
        f"login:{email_hash}".encode("utf-8")
    ).digest()

    return int.from_bytes(
        digest[:8],
        byteorder="big",
        signed=True,
    )


def is_login_allowed(
    db: Session,
    email: str,
) -> tuple[bool, int]:
    if not email or not email.strip():
        raise ValueError("Email is required")

    email_hash = hash_email(email)
    now = datetime.now(timezone.utc)
    window = timedelta(minutes=LOGIN_WINDOW_MINUTES)
    cutoff = now - window

    # Keep this transaction open until the caller records
    # a failure or clears failures and commits.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": _lock_key(email_hash)},
    )

    db.execute(
        delete(LoginRateLimitAttempt).where(
            LoginRateLimitAttempt.email_hash == email_hash,
            LoginRateLimitAttempt.attempted_at < cutoff,
        )
    )

    attempts = db.scalars(
        select(LoginRateLimitAttempt)
        .where(
            LoginRateLimitAttempt.email_hash == email_hash,
            LoginRateLimitAttempt.attempted_at >= cutoff,
        )
        .order_by(LoginRateLimitAttempt.attempted_at.asc())
    ).all()

    if len(attempts) >= LOGIN_MAX_FAILURES:
        oldest_attempt = attempts[0].attempted_at

        if oldest_attempt.tzinfo is None:
            oldest_attempt = oldest_attempt.replace(
                tzinfo=timezone.utc
            )

        retry_after = max(
            1,
            int(
                (
                    oldest_attempt + window - now
                ).total_seconds()
            ) + 1,
        )

        return False, retry_after

    return True, 0


def record_failed_login(
    db: Session,
    email: str,
) -> None:
    if not email or not email.strip():
        raise ValueError("Email is required")

    db.add(
        LoginRateLimitAttempt(
            email_hash=hash_email(email),
            attempted_at=datetime.now(timezone.utc),
        )
    )

    db.flush()


def clear_login_failures(
    db: Session,
    email: str,
) -> None:
    db.execute(
        delete(LoginRateLimitAttempt).where(
            LoginRateLimitAttempt.email_hash == hash_email(email)
        )
    )


def count_login_failures(
    db: Session,
    email: str,
) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(
        minutes=LOGIN_WINDOW_MINUTES
    )

    count = db.scalar(
        select(func.count(LoginRateLimitAttempt.id)).where(
            LoginRateLimitAttempt.email_hash == hash_email(email),
            LoginRateLimitAttempt.attempted_at >= cutoff,
        )
    )

    return count or 0
