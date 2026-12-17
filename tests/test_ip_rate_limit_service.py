
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.users.ip_rate_limit_models import IPRateLimitAttempt
from backend.users.ip_rate_limit_service import check_ip_rate_limit
from backend.users.ip_rate_limit_service import cleanup_expired_ip_attempts


def count_attempts(db_session, ip_address, endpoint):
    return len(
        db_session.scalars(
            select(IPRateLimitAttempt).where(
                IPRateLimitAttempt.ip_address == ip_address,
                IPRateLimitAttempt.endpoint == endpoint,
            )
        ).all()
    )


def test_first_registration_attempt_is_allowed(db_session):
    allowed, retry_after = check_ip_rate_limit(
        db_session, "192.0.2.1", "register"
    )

    assert allowed is True
    assert retry_after == 0
    assert count_attempts(db_session, "192.0.2.1", "register") == 1


def test_registration_blocks_after_five_attempts(db_session):
    ip = "192.0.2.2"

    for _ in range(5):
        allowed, retry_after = check_ip_rate_limit(
            db_session, ip, "register"
        )
        assert allowed is True
        assert retry_after == 0

    allowed, retry_after = check_ip_rate_limit(
        db_session, ip, "register"
    )

    assert allowed is False
    assert retry_after > 0
    assert count_attempts(db_session, ip, "register") == 5


def test_resend_blocks_after_ten_attempts(db_session):
    ip = "192.0.2.3"

    for _ in range(10):
        allowed, retry_after = check_ip_rate_limit(
            db_session, ip, "resend-verification"
        )
        assert allowed is True
        assert retry_after == 0

    allowed, retry_after = check_ip_rate_limit(
        db_session, ip, "resend-verification"
    )

    assert allowed is False
    assert retry_after > 0
    assert count_attempts(
        db_session, ip, "resend-verification"
    ) == 10


def test_limits_are_separate_per_ip(db_session):
    for _ in range(5):
        allowed, _ = check_ip_rate_limit(
            db_session, "192.0.2.4", "register"
        )
        assert allowed is True

    allowed, retry_after = check_ip_rate_limit(
        db_session, "192.0.2.4", "register"
    )
    assert allowed is False
    assert retry_after > 0

    allowed, retry_after = check_ip_rate_limit(
        db_session, "192.0.2.5", "register"
    )
    assert allowed is True
    assert retry_after == 0


def test_limits_are_separate_per_endpoint(db_session):
    ip = "192.0.2.6"

    for _ in range(5):
        allowed, _ = check_ip_rate_limit(db_session, ip, "register")
        assert allowed is True

    allowed, _ = check_ip_rate_limit(db_session, ip, "register")
    assert allowed is False

    allowed, retry_after = check_ip_rate_limit(
        db_session, ip, "resend-verification"
    )

    assert allowed is True
    assert retry_after == 0


def test_expired_attempts_do_not_count(db_session):
    ip = "192.0.2.7"

    db_session.add(
        IPRateLimitAttempt(
            ip_address=ip,
            endpoint="register",
            attempted_at=datetime.now(timezone.utc)
            - timedelta(minutes=20),
        )
    )
    db_session.flush()

    allowed, retry_after = check_ip_rate_limit(
        db_session, ip, "register"
    )

    assert allowed is True
    assert retry_after == 0
    assert count_attempts(db_session, ip, "register") == 1


def test_unknown_endpoint_is_rejected(db_session):
    try:
        check_ip_rate_limit(db_session, "192.0.2.8", "unknown")
    except ValueError as exc:
        assert "Unknown rate-limit endpoint" in str(exc)
    else:
        raise AssertionError("Expected ValueError")


from concurrent.futures import ThreadPoolExecutor

from sqlalchemy.orm import Session


def test_concurrent_requests_cannot_exceed_registration_limit(test_engine):
    ip = "192.0.2.100"

    def make_request():
        with Session(test_engine) as session:
            try:
                allowed, retry_after = check_ip_rate_limit(
                    session,
                    ip,
                    "register",
                )

                if allowed:
                    session.commit()
                else:
                    session.rollback()

                return allowed, retry_after

            except Exception:
                session.rollback()
                raise

    # Send 20 simultaneous requests from the same IP.
    with ThreadPoolExecutor(max_workers=20) as executor:
        results = list(executor.map(lambda _: make_request(), range(20)))

    allowed_count = sum(1 for allowed, _ in results if allowed)
    blocked_count = sum(1 for allowed, _ in results if not allowed)

    assert allowed_count == 5
    assert blocked_count == 15

    with Session(test_engine) as session:
        stored_attempts = count_attempts(
            session,
            ip,
            "register",
        )

    assert stored_attempts == 5


def test_cleanup_deletes_expired_records(db_session):
    now = datetime.now(timezone.utc)

    db_session.add_all([
        IPRateLimitAttempt(
            ip_address="192.0.2.201",
            endpoint="register",
            attempted_at=now - timedelta(minutes=20),
        ),
        IPRateLimitAttempt(
            ip_address="192.0.2.202",
            endpoint="resend-verification",
            attempted_at=now - timedelta(minutes=30),
        ),
    ])
    db_session.flush()

    deleted = cleanup_expired_ip_attempts(db_session, now=now)

    assert deleted == 2
    assert count_attempts(
        db_session, "192.0.2.201", "register"
    ) == 0
    assert count_attempts(
        db_session, "192.0.2.202", "resend-verification"
    ) == 0


def test_cleanup_preserves_recent_records(db_session):
    now = datetime.now(timezone.utc)

    db_session.add(
        IPRateLimitAttempt(
            ip_address="192.0.2.203",
            endpoint="register",
            attempted_at=now - timedelta(minutes=5),
        )
    )
    db_session.flush()

    deleted = cleanup_expired_ip_attempts(db_session, now=now)

    assert deleted == 0
    assert count_attempts(
        db_session, "192.0.2.203", "register"
    ) == 1


def test_cleanup_preserves_record_exactly_at_cutoff(db_session):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=15)

    db_session.add(
        IPRateLimitAttempt(
            ip_address="192.0.2.204",
            endpoint="register",
            attempted_at=cutoff,
        )
    )
    db_session.flush()

    deleted = cleanup_expired_ip_attempts(db_session, now=now)

    assert deleted == 0
    assert count_attempts(
        db_session, "192.0.2.204", "register"
    ) == 1


def test_cleanup_returns_correct_deletion_count(db_session):
    now = datetime.now(timezone.utc)

    db_session.add_all([
        IPRateLimitAttempt(
            ip_address=f"192.0.2.{210 + number}",
            endpoint="register",
            attempted_at=now - timedelta(minutes=25),
        )
        for number in range(4)
    ])
    db_session.flush()

    deleted = cleanup_expired_ip_attempts(db_session, now=now)

    assert deleted == 4


def test_cleanup_handles_empty_table(db_session):
    deleted = cleanup_expired_ip_attempts(db_session)

    assert deleted == 0
