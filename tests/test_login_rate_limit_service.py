
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.users.login_rate_limit_models import LoginRateLimitAttempt
from backend.users.login_rate_limit_service import (
    LOGIN_MAX_FAILURES,
    clear_login_failures,
    count_login_failures,
    hash_email,
    is_login_allowed,
    record_failed_login,
)


def test_email_hash_is_normalized():
    assert hash_email("Test@example.com") == hash_email(
        " test@example.com "
    )


def test_email_hash_does_not_store_plain_email():
    hashed = hash_email("test@example.com")

    assert len(hashed) == 64
    assert hashed != "test@example.com"


def test_first_login_attempt_is_allowed(db_session):
    allowed, retry_after = is_login_allowed(
        db_session,
        "test@example.com",
    )

    assert allowed is True
    assert retry_after == 0


def test_login_blocks_after_five_failed_attempts(db_session):
    email = "test@example.com"

    for _ in range(LOGIN_MAX_FAILURES):
        allowed, retry_after = is_login_allowed(
            db_session,
            email,
        )

        assert allowed is True
        assert retry_after == 0

        record_failed_login(db_session, email)
        db_session.commit()

    allowed, retry_after = is_login_allowed(db_session, email)

    assert allowed is False
    assert retry_after > 0
    assert count_login_failures(db_session, email) == 5


def test_failed_attempts_are_separate_per_email(db_session):
    email_one = "one@example.com"
    email_two = "two@example.com"

    for _ in range(LOGIN_MAX_FAILURES):
        record_failed_login(db_session, email_one)

    db_session.commit()

    allowed, retry_after = is_login_allowed(
        db_session,
        email_two,
    )

    assert allowed is True
    assert retry_after == 0


def test_expired_attempts_do_not_count(db_session):
    email = "expired@example.com"
    email_hash = hash_email(email)

    db_session.add(
        LoginRateLimitAttempt(
            email_hash=email_hash,
            attempted_at=datetime.now(timezone.utc)
            - timedelta(minutes=20),
        )
    )
    db_session.commit()

    allowed, retry_after = is_login_allowed(db_session, email)

    assert allowed is True
    assert retry_after == 0


def test_clear_login_failures(db_session):
    email = "clear@example.com"

    for _ in range(LOGIN_MAX_FAILURES):
        record_failed_login(db_session, email)

    db_session.commit()

    assert count_login_failures(db_session, email) == 5

    clear_login_failures(db_session, email)
    db_session.commit()

    assert count_login_failures(db_session, email) == 0

    allowed, retry_after = is_login_allowed(db_session, email)

    assert allowed is True
    assert retry_after == 0


def test_count_login_failures(db_session):
    email = "count@example.com"

    for _ in range(3):
        record_failed_login(db_session, email)

    db_session.commit()

    assert count_login_failures(db_session, email) == 3


def test_concurrent_failed_attempts_cannot_exceed_limit(test_engine):
    email = "concurrent@example.com"

    def make_attempt():
        with Session(test_engine) as session:
            try:
                allowed, retry_after = is_login_allowed(
                    session,
                    email,
                )

                if allowed:
                    record_failed_login(session, email)
                    session.commit()
                else:
                    session.rollback()

                return allowed, retry_after

            except Exception:
                session.rollback()
                raise

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(
            executor.map(lambda _: make_attempt(), range(10))
        )

    allowed_count = sum(1 for allowed, _ in results if allowed)
    blocked_count = sum(1 for allowed, _ in results if not allowed)

    assert allowed_count == LOGIN_MAX_FAILURES
    assert blocked_count == 10 - LOGIN_MAX_FAILURES

    with Session(test_engine) as session:
        stored_attempts = session.scalars(
            select(LoginRateLimitAttempt).where(
                LoginRateLimitAttempt.email_hash == hash_email(email)
            )
        ).all()

    assert len(stored_attempts) == LOGIN_MAX_FAILURES
