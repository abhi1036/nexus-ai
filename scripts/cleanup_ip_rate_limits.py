
import logging

from backend.database.connection import SessionLocal
from backend.users.ip_rate_limit_service import cleanup_expired_ip_attempts


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger(__name__)


def main():
    db = SessionLocal()

    try:
        deleted_count = cleanup_expired_ip_attempts(db)

        db.commit()

        logger.info(
            "IP rate-limit cleanup completed. Deleted %s expired records.",
            deleted_count,
        )

    except Exception:
        db.rollback()
        logger.exception("IP rate-limit cleanup failed.")
        raise

    finally:
        db.close()


if __name__ == "__main__":
    main()
