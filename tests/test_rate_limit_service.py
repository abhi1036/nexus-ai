
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.users.models import User
from backend.users.rate_limit_models import EmailVerificationAttempt
from backend.users.rate_limit_service import can_resend_verification


def create_user(db_session, email):
    user = User(
        email=email,
        password_hash="test-password-hash",
        is_verified=False,
        is_active=True
    )
    db_session.add(user)
    db_session.flush()
    return user


def test_first_resend_attempt_is_allowed(db_session):
    user = create_user(db_session, "first@example.com")

    assert can_resend_verification(db_session, user) is True

    attempts = db_session.scalars(
        select(EmailVerificationAttempt).where(
            EmailVerificationAttempt.user_id == user.id
        )
    ).all()

    assert len(attempts) == 1


def test_resend_cooldown_blocks_second_attempt(db_session):
    user = create_user(db_session, "cooldown@example.com")

    assert can_resend_verification(db_session, user) is True
    assert can_resend_verification(db_session, user) is False


def test_maximum_five_attempts_per_24_hours(db_session):
    user = create_user(db_session, "limit@example.com")

    for _ in range(5):
        assert can_resend_verification(db_session, user) is True

        # Simulate the cooldown having elapsed.
        latest_attempt = db_session.scalar(
            select(EmailVerificationAttempt)
            .where(EmailVerificationAttempt.user_id == user.id)
            .order_by(EmailVerificationAttempt.attempted_at.desc())
        )

        latest_attempt.attempted_at -= timedelta(seconds=61)
        db_session.flush()

    assert can_resend_verification(db_session, user) is False


def test_attempts_older_than_24_hours_are_removed(db_session):
    user = create_user(db_session, "expired@example.com")

    old_attempt = EmailVerificationAttempt(
        user_id=user.id,
        email=user.email,
        attempted_at=datetime.now(timezone.utc) - timedelta(hours=25)
    )

    db_session.add(old_attempt)
    db_session.flush()

    assert can_resend_verification(db_session, user) is True

    remaining_attempts = db_session.scalars(
        select(EmailVerificationAttempt).where(
            EmailVerificationAttempt.user_id == user.id
        )
    ).all()

    assert len(remaining_attempts) == 1


def test_rate_limits_are_per_user(db_session):
    user_a = create_user(db_session, "usera@example.com")
    user_b = create_user(db_session, "userb@example.com")

    assert can_resend_verification(db_session, user_a) is True
    assert can_resend_verification(db_session, user_b) is True

    assert can_resend_verification(db_session, user_a) is False
    assert can_resend_verification(db_session, user_b) is False
