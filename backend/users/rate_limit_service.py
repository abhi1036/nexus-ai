
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.users.models import User
from backend.users.rate_limit_models import EmailVerificationAttempt


RESEND_COOLDOWN_SECONDS = 60
RESEND_MAX_ATTEMPTS = 5
RESEND_WINDOW_HOURS = 24


def can_resend_verification(
    db: Session,
    user: User
) -> bool:
    """
    Check and record an email verification resend attempt.

    The caller must commit the transaction if True is returned.
    A False result means the request is rate-limited.
    """

    # Serialize requests for this user.
    locked_user = db.execute(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
    ).scalar_one_or_none()

    if locked_user is None:
        return False

    now = datetime.now(timezone.utc)
    window_start = now - timedelta(hours=RESEND_WINDOW_HOURS)

    # Remove expired rate-limit records.
    db.execute(
        delete(EmailVerificationAttempt).where(
            EmailVerificationAttempt.user_id == locked_user.id,
            EmailVerificationAttempt.attempted_at < window_start
        )
    )

    # Find the most recent attempt.
    last_attempt = db.scalar(
        select(func.max(EmailVerificationAttempt.attempted_at))
        .where(
            EmailVerificationAttempt.user_id == locked_user.id
        )
    )

    if last_attempt is not None:
        if last_attempt.tzinfo is None:
            last_attempt = last_attempt.replace(tzinfo=timezone.utc)

        elapsed = (now - last_attempt).total_seconds()

        if elapsed < RESEND_COOLDOWN_SECONDS:
            return False

    # Count attempts in the rolling 24-hour window.
    attempt_count = db.scalar(
        select(func.count(EmailVerificationAttempt.id))
        .where(
            EmailVerificationAttempt.user_id == locked_user.id,
            EmailVerificationAttempt.attempted_at >= window_start
        )
    ) or 0

    if attempt_count >= RESEND_MAX_ATTEMPTS:
        return False

    # Record this allowed attempt.
    db.add(
        EmailVerificationAttempt(
            user_id=locked_user.id,
            email=locked_user.email,
            attempted_at=now
        )
    )

    db.flush()

    return True
