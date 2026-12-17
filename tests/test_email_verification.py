
from datetime import datetime, timedelta, timezone
from sqlalchemy import select

from backend.users.models import User
from backend.users.verification import (
    generate_verification_token,
    hash_verification_token,
)
from backend.users.verification_models import EmailVerificationToken
from backend.users.verification_service import (
    create_verification_token,
    verify_email_token,
)


def create_user(db_session, email="verify@example.com"):
    user = User(
        email=email,
        password_hash="test-password-hash",
        is_active=True,
        is_verified=False,
    )
    db_session.add(user)
    db_session.flush()
    return user


def test_token_generation():
    raw_token, token_hash, expires_at = generate_verification_token()

    assert raw_token
    assert len(token_hash) == 64
    assert token_hash == hash_verification_token(raw_token)
    assert raw_token != token_hash
    assert expires_at > datetime.now(timezone.utc)


def test_generated_tokens_are_unique():
    first = generate_verification_token()
    second = generate_verification_token()

    assert first[0] != second[0]
    assert first[1] != second[1]


def test_create_verification_token(db_session):
    user = create_user(db_session)

    raw_token = create_verification_token(db_session, user)

    stored_token = db_session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )

    assert stored_token is not None
    assert stored_token.token_hash == hash_verification_token(raw_token)
    assert stored_token.token_hash != raw_token
    assert stored_token.expires_at > datetime.now(timezone.utc)


def test_new_token_replaces_old_token(db_session):
    user = create_user(db_session)

    old_raw_token = create_verification_token(db_session, user)
    new_raw_token = create_verification_token(db_session, user)

    tokens = db_session.scalars(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    ).all()

    assert len(tokens) == 1
    assert tokens[0].token_hash == hash_verification_token(new_raw_token)
    assert tokens[0].token_hash != hash_verification_token(old_raw_token)


def test_successful_email_verification(db_session):
    user = create_user(db_session)

    raw_token = create_verification_token(db_session, user)

    result = verify_email_token(db_session, raw_token)

    assert result is True
    assert user.is_verified is True

    remaining_tokens = db_session.scalars(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    ).all()

    assert remaining_tokens == []


def test_invalid_token_is_rejected(db_session):
    user = create_user(db_session)

    result = verify_email_token(db_session, "invalid-token")

    assert result is False
    assert user.is_verified is False


def test_expired_token_is_rejected(db_session):
    user = create_user(db_session)

    raw_token = create_verification_token(db_session, user)

    stored_token = db_session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )

    stored_token.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.flush()

    result = verify_email_token(db_session, raw_token)

    assert result is False
    assert user.is_verified is False

    assert db_session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    ) is None


def test_verification_token_cannot_be_reused(db_session):
    user = create_user(db_session)

    raw_token = create_verification_token(db_session, user)

    first_result = verify_email_token(db_session, raw_token)
    second_result = verify_email_token(db_session, raw_token)

    assert first_result is True
    assert second_result is False
    assert user.is_verified is True


def test_verification_only_affects_token_owner(db_session):
    first_user = create_user(db_session, "first@example.com")
    second_user = create_user(db_session, "second@example.com")

    raw_token = create_verification_token(db_session, first_user)

    result = verify_email_token(db_session, raw_token)

    assert result is True
    assert first_user.is_verified is True
    assert second_user.is_verified is False
