
import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, text

from backend.database.connection import SessionLocal, engine

# Register ORM models before executing ORM statements.
from backend.sessions.models import Conversation, Message
from backend.users.models import User
from backend.users.ip_rate_limit_models import IPRateLimitAttempt
from backend.users.login_rate_limit_models import LoginRateLimitAttempt
from backend.users.rate_limit_models import EmailVerificationAttempt
from backend.users.token_revocation_models import RevokedToken
from backend.users.verification_models import EmailVerificationToken

from backend.users.ip_rate_limit_service import cleanup_expired_ip_attempts
from backend.users.login_rate_limit_service import LOGIN_WINDOW_MINUTES
from backend.users.rate_limit_service import RESEND_WINDOW_HOURS
from backend.users.token_revocation_service import cleanup_expired_revoked_tokens


logger = logging.getLogger(__name__)

CLEANUP_INTERVAL_SECONDS = 15 * 60
LEADER_RETRY_SECONDS = 10
CLEANUP_LOCK_KEY = 741852963


def delete_expired_verification_tokens(db, now: datetime) -> int:
    result = db.execute(
        delete(EmailVerificationToken)
        .where(EmailVerificationToken.expires_at <= now)
        .returning(EmailVerificationToken.id)
    )
    return len(result.scalars().all())


def delete_expired_login_attempts(db, now: datetime) -> int:
    cutoff = now - timedelta(minutes=LOGIN_WINDOW_MINUTES)

    result = db.execute(
        delete(LoginRateLimitAttempt)
        .where(LoginRateLimitAttempt.attempted_at < cutoff)
        .returning(LoginRateLimitAttempt.id)
    )
    return len(result.scalars().all())


def delete_expired_email_verification_attempts(
    db,
    now: datetime,
) -> int:
    cutoff = now - timedelta(hours=RESEND_WINDOW_HOURS)

    result = db.execute(
        delete(EmailVerificationAttempt)
        .where(EmailVerificationAttempt.attempted_at < cutoff)
        .returning(EmailVerificationAttempt.id)
    )
    return len(result.scalars().all())


def run_cleanup_cycle() -> None:
    """Run all maintenance operations in one database transaction."""

    db = SessionLocal()

    try:
        now = datetime.now(timezone.utc)

        deleted_revoked = cleanup_expired_revoked_tokens(db, now)
        deleted_ip = cleanup_expired_ip_attempts(db, now)
        deleted_login = delete_expired_login_attempts(db, now)
        deleted_verification = delete_expired_verification_tokens(db, now)
        deleted_resend = delete_expired_email_verification_attempts(db, now)

        db.commit()

        logger.info(
            "Cleanup completed: revoked_tokens=%s, "
            "ip_rate_limit_attempts=%s, login_rate_limit_attempts=%s, "
            "email_verification_tokens=%s, "
            "email_verification_attempts=%s",
            deleted_revoked,
            deleted_ip,
            deleted_login,
            deleted_verification,
            deleted_resend,
        )

    except Exception:
        db.rollback()
        logger.exception("Background cleanup failed.")
        raise

    finally:
        db.close()


def run_cleanup_leader(stop_event: threading.Event) -> None:
    """
    Elect one cleanup leader using a PostgreSQL session-level lock.

    The dedicated connection holds the lock between cleanup cycles.
    If the process or connection dies, PostgreSQL releases the lock.
    """

    while not stop_event.is_set():
        try:
            with engine.connect() as lock_connection:
                lock_acquired = lock_connection.scalar(
                    text("SELECT pg_try_advisory_lock(:lock_key)"),
                    {"lock_key": CLEANUP_LOCK_KEY},
                )

                lock_connection.commit()

                if not lock_acquired:
                    logger.info(
                        "Another application process is the cleanup leader."
                    )
                    stop_event.wait(LEADER_RETRY_SECONDS)
                    continue

                logger.info("This process acquired the cleanup leader lock.")

                try:
                    while not stop_event.is_set():
                        run_cleanup_cycle()
                        stop_event.wait(CLEANUP_INTERVAL_SECONDS)

                finally:
                    lock_connection.execute(
                        text("SELECT pg_advisory_unlock(:lock_key)"),
                        {"lock_key": CLEANUP_LOCK_KEY},
                    )
                    lock_connection.commit()

                    logger.info("Cleanup leader lock released.")

        except Exception:
            logger.exception(
                "Cleanup leader encountered an error; retrying."
            )
            stop_event.wait(LEADER_RETRY_SECONDS)


async def cleanup_worker(stop_event: threading.Event) -> None:
    """Run the blocking leader loop without blocking the event loop."""

    logger.info("Nexus AI cleanup worker started.")

    try:
        await asyncio.to_thread(run_cleanup_leader, stop_event)
    finally:
        logger.info("Nexus AI cleanup worker stopped.")
