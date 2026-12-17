
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.users.models import User
from backend.users.chat_rate_limit_models import ChatRateLimitAttempt
from backend.users.chat_rate_limit_service import (
    check_chat_rate_limit,
    cleanup_expired_chat_attempts,
)


def create_test_user(db):
    """Create a real user so rate-limit records satisfy the FK constraint."""
    user = User(
        email=f"{uuid4()}@example.test",
        password_hash="test-only-password-hash",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    db.flush()
    return user.id


def count_attempts(db, user_id):
    return db.scalar(
        select(func.count())
        .select_from(ChatRateLimitAttempt)
        .where(ChatRateLimitAttempt.user_id == user_id)
    )


def test_first_chat_request_is_allowed(db_session):
    user_id = create_test_user(db_session)

    allowed, retry_after = check_chat_rate_limit(db_session, user_id)

    assert allowed is True
    assert retry_after == 0
    assert count_attempts(db_session, user_id) == 1


def test_blocks_after_ten_requests_per_minute(db_session):
    user_id = create_test_user(db_session)

    for _ in range(10):
        allowed, _ = check_chat_rate_limit(db_session, user_id)
        assert allowed is True

    allowed, retry_after = check_chat_rate_limit(db_session, user_id)

    assert allowed is False
    assert retry_after > 0
    assert count_attempts(db_session, user_id) == 10


def test_blocks_after_one_hundred_requests_per_day(db_session):
    user_id = create_test_user(db_session)
    now = datetime.now(timezone.utc)

    for number in range(100):
        allowed, _ = check_chat_rate_limit(
            db_session,
            user_id,
            now=now + timedelta(minutes=2 * number),
        )
        assert allowed is True

    allowed, retry_after = check_chat_rate_limit(
        db_session,
        user_id,
        now=now + timedelta(minutes=200),
    )

    assert allowed is False
    assert retry_after > 0
    assert count_attempts(db_session, user_id) == 100


def test_limits_are_separate_per_user(db_session):
    user_one = create_test_user(db_session)
    user_two = create_test_user(db_session)

    for _ in range(10):
        allowed, _ = check_chat_rate_limit(db_session, user_one)
        assert allowed is True

    blocked, _ = check_chat_rate_limit(db_session, user_one)
    allowed, retry_after = check_chat_rate_limit(db_session, user_two)

    assert blocked is False
    assert allowed is True
    assert retry_after == 0


def test_expired_attempts_do_not_count(db_session):
    user_id = create_test_user(db_session)
    now = datetime.now(timezone.utc)

    db_session.add(
        ChatRateLimitAttempt(
            user_id=user_id,
            attempted_at=now - timedelta(hours=25),
        )
    )
    db_session.flush()

    allowed, retry_after = check_chat_rate_limit(
        db_session,
        user_id,
        now=now,
    )

    assert allowed is True
    assert retry_after == 0
    assert count_attempts(db_session, user_id) == 1


def test_concurrent_requests_cannot_exceed_minute_limit(test_engine):
    # Commit the user so all concurrent database sessions can see it.
    with Session(test_engine) as setup_session:
        user_id = create_test_user(setup_session)
        setup_session.commit()

    def make_request():
        with Session(test_engine) as session:
            try:
                result = check_chat_rate_limit(session, user_id)

                if result[0]:
                    session.commit()
                else:
                    session.rollback()

                return result
            except Exception:
                session.rollback()
                raise

    try:
        with ThreadPoolExecutor(max_workers=20) as executor:
            results = list(executor.map(lambda _: make_request(), range(20)))

        allowed_count = sum(1 for allowed, _ in results if allowed)
        blocked_count = sum(1 for allowed, _ in results if not allowed)

        assert allowed_count == 10
        assert blocked_count == 10

        with Session(test_engine) as verify_session:
            assert count_attempts(verify_session, user_id) == 10

    finally:
        # The database FK uses ON DELETE CASCADE for attempt records.
        with Session(test_engine) as cleanup_session:
            user = cleanup_session.get(User, user_id)
            if user is not None:
                cleanup_session.delete(user)
                cleanup_session.commit()


def test_cleanup_deletes_expired_attempts(db_session):
    user_id = create_test_user(db_session)
    now = datetime.now(timezone.utc)

    db_session.add_all(
        [
            ChatRateLimitAttempt(
                user_id=user_id,
                attempted_at=now - timedelta(hours=25),
            ),
            ChatRateLimitAttempt(
                user_id=user_id,
                attempted_at=now - timedelta(minutes=10),
            ),
        ]
    )
    db_session.flush()

    deleted_count = cleanup_expired_chat_attempts(
        db_session,
        now=now,
    )

    assert deleted_count == 1
    assert count_attempts(db_session, user_id) == 1
