from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from backend.users.chat_rate_limit_models import ChatRateLimitAttempt


CHAT_REQUESTS_PER_MINUTE = 10
CHAT_REQUESTS_PER_DAY = 100

MINUTE_WINDOW = timedelta(minutes=1)
DAY_WINDOW = timedelta(hours=24)


def _lock_key(user_id: UUID) -> int:
    """Generate a stable PostgreSQL advisory lock key."""

    digest = sha256(
        f"chat:{user_id}".encode("utf-8")
    ).digest()

    return int.from_bytes(
        digest[:8],
        byteorder="big",
        signed=True,
    )


def _get_retry_after(
    oldest_attempt: datetime,
    window: timedelta,
    now: datetime,
) -> int:
    """Calculate seconds until the oldest attempt expires."""

    if oldest_attempt.tzinfo is None:
        oldest_attempt = oldest_attempt.replace(
            tzinfo=timezone.utc
        )

    return max(
        1,
        int(
            (oldest_attempt + window - now).total_seconds()
        ) + 1,
    )


def check_chat_rate_limit(
    db: Session,
    user_id: UUID,
    now: datetime | None = None,
) -> tuple[bool, int]:
    """
    Atomically check and record an accepted chat request.

    Returns:
        (allowed, retry_after_seconds)

    The caller must commit when allowed and rollback when blocked.
    """

    if now is None:
        now = datetime.now(timezone.utc)

    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    minute_cutoff = now - MINUTE_WINDOW
    day_cutoff = now - DAY_WINDOW

    # Serialize rate-limit checks for the same user across workers.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": _lock_key(user_id)},
    )

    # Remove this user's expired attempts.
    db.execute(
        delete(ChatRateLimitAttempt).where(
            ChatRateLimitAttempt.user_id == user_id,
            ChatRateLimitAttempt.attempted_at < day_cutoff,
        )
    )

    # Retrieve attempts from the last minute.
    minute_attempts = db.scalars(
        select(ChatRateLimitAttempt.attempted_at)
        .where(
            ChatRateLimitAttempt.user_id == user_id,
            ChatRateLimitAttempt.attempted_at >= minute_cutoff,
        )
        .order_by(ChatRateLimitAttempt.attempted_at.asc())
    ).all()

    # Retrieve attempts from the last 24 hours.
    day_attempts = db.scalars(
        select(ChatRateLimitAttempt.attempted_at)
        .where(
            ChatRateLimitAttempt.user_id == user_id,
            ChatRateLimitAttempt.attempted_at >= day_cutoff,
        )
        .order_by(ChatRateLimitAttempt.attempted_at.asc())
    ).all()

    retry_after = 0

    if len(minute_attempts) >= CHAT_REQUESTS_PER_MINUTE:
        retry_after = max(
            retry_after,
            _get_retry_after(
                minute_attempts[0],
                MINUTE_WINDOW,
                now,
            ),
        )

    if len(day_attempts) >= CHAT_REQUESTS_PER_DAY:
        retry_after = max(
            retry_after,
            _get_retry_after(
                day_attempts[0],
                DAY_WINDOW,
                now,
            ),
        )

    if retry_after > 0:
        return False, retry_after

    db.add(
        ChatRateLimitAttempt(
            user_id=user_id,
            attempted_at=now,
        )
    )

    db.flush()

    return True, 0


def cleanup_expired_chat_attempts(
    db: Session,
    now: datetime | None = None,
) -> int:
    """Delete chat rate-limit records older than 24 hours."""

    if now is None:
        now = datetime.now(timezone.utc)

    cutoff = now - DAY_WINDOW

    result = db.execute(
        delete(ChatRateLimitAttempt)
        .where(ChatRateLimitAttempt.attempted_at < cutoff)
        .returning(ChatRateLimitAttempt.id)
    )

    return len(result.scalars().all())
