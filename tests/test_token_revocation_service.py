
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

from backend.users.token_revocation_models import RevokedToken
from backend.users.token_revocation_service import (
    cleanup_expired_revoked_tokens,
)


def test_cleanup_deletes_expired_revoked_tokens(db_session):
    now = datetime.now(timezone.utc)

    expired_token = RevokedToken(
        jti=str(uuid4()),
        expires_at=now - timedelta(minutes=10),
    )

    active_token = RevokedToken(
        jti=str(uuid4()),
        expires_at=now + timedelta(minutes=10),
    )

    db_session.add_all([expired_token, active_token])
    db_session.flush()

    deleted_count = cleanup_expired_revoked_tokens(
        db_session,
        now=now,
    )

    assert deleted_count == 1

    remaining_tokens = db_session.scalars(
        select(RevokedToken)
    ).all()

    assert len(remaining_tokens) == 1
    assert remaining_tokens[0].jti == active_token.jti


def test_cleanup_deletes_tokens_at_expiration_boundary(db_session):
    now = datetime.now(timezone.utc)

    token = RevokedToken(
        jti=str(uuid4()),
        expires_at=now,
    )

    db_session.add(token)
    db_session.flush()

    deleted_count = cleanup_expired_revoked_tokens(
        db_session,
        now=now,
    )

    assert deleted_count == 1


def test_cleanup_returns_zero_when_no_expired_tokens_exist(db_session):
    now = datetime.now(timezone.utc)

    token = RevokedToken(
        jti=str(uuid4()),
        expires_at=now + timedelta(hours=1),
    )

    db_session.add(token)
    db_session.flush()

    deleted_count = cleanup_expired_revoked_tokens(
        db_session,
        now=now,
    )

    assert deleted_count == 0
