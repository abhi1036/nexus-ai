
import logging

from alembic import command
from alembic.config import Config

from backend.database.connection import PROJECT_ROOT


logger = logging.getLogger(__name__)


def init_db() -> None:
    """Initialize the database using Alembic migrations."""

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))

    logger.info("Initializing database using Alembic migrations...")

    try:
        command.upgrade(alembic_config, "head")

    except Exception:
        logger.exception("Database initialization failed.")
        raise

    logger.info("Database initialization completed successfully.")


if __name__ == "__main__":
    from backend.core.logging_config import configure_logging

    configure_logging()
    init_db()
