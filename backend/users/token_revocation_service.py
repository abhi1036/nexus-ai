
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.users.token_revocation_models import RevokedToken


def revoke_token(
    db: Session,
    jti: str,
    expires_at: datetime,
) -> None:
    """Add a JWT identifier to the revocation table."""

    existing_token = db.scalar(
        select(RevokedToken).where(
            RevokedToken.jti == jti
        )
    )

    if existing_token is not None:
        return

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(
            tzinfo=timezone.utc
        )

    revoked_token = RevokedToken(
        jti=jti,
        expires_at=expires_at,
    )

    db.add(revoked_token)
    db.flush()


def is_token_revoked(
    db: Session,
    jti: str,
) -> bool:
    """Check whether a JWT identifier has been revoked."""

    revoked_token = db.scalar(
        select(RevokedToken.id).where(
            RevokedToken.jti == jti
        )
    )

    return revoked_token is not None



def cleanup_expired_revoked_tokens(
    db: Session,
    now: datetime | None = None,
) -> int:
    """
    Delete revoked tokens whose JWT expiration has passed.

    The caller is responsible for committing the transaction.
    """

    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    result = db.execute(
        delete(RevokedToken)
        .where(RevokedToken.expires_at <= now)
        .returning(RevokedToken.id)
    )

    deleted_ids = result.scalars().all()

    return len(deleted_ids)
