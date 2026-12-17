from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.users.models import User
from backend.users.verification import (
    generate_verification_token,
    hash_verification_token,
)
from backend.users.verification_models import EmailVerificationToken


def create_verification_token(
    db: Session,
    user: User
) -> str:
    """
    Create a new verification token.

    Removes previous tokens for the user and stores
    only the SHA-256 hash of the new token.
    """
    db.execute(
        delete(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )

    raw_token, token_hash, expires_at = generate_verification_token()

    verification_record = EmailVerificationToken(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=expires_at,
    )

    db.add(verification_record)
    db.flush()

    return raw_token


def verify_email_token(
    db: Session,
    raw_token: str
) -> bool:
    """
    Validate a verification token and mark its user as verified.

    Returns True if verification succeeds, otherwise False.
    """
    token_hash = hash_verification_token(raw_token)

    verification_record = db.execute(
        select(EmailVerificationToken)
        .where(EmailVerificationToken.token_hash == token_hash)
        .with_for_update()
    ).scalar_one_or_none()

    if verification_record is None:
        return False

    now = datetime.now(timezone.utc)

    if verification_record.expires_at <= now:
        db.delete(verification_record)
        db.flush()
        return False

    user = db.execute(
        select(User)
        .where(User.id == verification_record.user_id)
        .with_for_update()
    ).scalar_one_or_none()

    if user is None:
        db.delete(verification_record)
        db.flush()
        return False

    user.is_verified = True

    # Remove all outstanding verification tokens for this user.
    db.execute(
        delete(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )

    db.flush()
    return True


def delete_user_verification_tokens(
    db: Session,
    user_id: UUID
) -> None:
    """Delete all outstanding verification tokens for a user."""
    db.execute(
        delete(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user_id
        )
    )
    db.flush()