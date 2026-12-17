
import logging
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

PROVISION_LOCK_KEY = 963852741


def provision_database() -> None:
    """Create the database and apply migrations under one advisory lock."""

    load_dotenv(dotenv_path=ENV_FILE, override=False)

    database_url = os.getenv("DATABASE_URL")
    admin_url = os.getenv("DB_ADMIN_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL is missing.")

    if not admin_url:
        raise RuntimeError("DB_ADMIN_URL is missing.")

    target_database = make_url(database_url).database

    if not target_database:
        raise RuntimeError("DATABASE_URL must specify a database name.")

    logger.info(
        "Starting database provisioning for '%s'.",
        target_database,
    )

    admin_engine = None

    try:
        admin_engine = create_engine(
            admin_url,
            pool_pre_ping=True,
            isolation_level="AUTOCOMMIT",
        )

        with admin_engine.connect() as connection:
            connection.execute(
                text("SELECT pg_advisory_lock(:lock_key)"),
                {"lock_key": PROVISION_LOCK_KEY},
            )

            logger.info("Database provisioning lock acquired.")

            try:
                database_exists = connection.execute(
                    text(
                        "SELECT 1 FROM pg_database WHERE datname = :database_name"
                    ),
                    {"database_name": target_database},
                ).scalar_one_or_none()

                if database_exists:
                    logger.info(
                        "Database '%s' already exists. Keeping existing database.",
                        target_database,
                    )

                else:
                    quoted_database = (
                        connection.dialect.identifier_preparer.quote(
                            target_database
                        )
                    )

                    connection.exec_driver_sql(
                        f"CREATE DATABASE {quoted_database}"
                    )

                    logger.info(
                        "Database '%s' created successfully.",
                        target_database,
                    )

                # Keep the advisory lock while migrations execute.
                alembic_config = Config(
                    str(PROJECT_ROOT / "alembic.ini")
                )

                logger.info("Applying database migrations...")

                command.upgrade(alembic_config, "head")

                logger.info(
                    "Database provisioning and migrations completed successfully."
                )

            finally:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:lock_key)"),
                    {"lock_key": PROVISION_LOCK_KEY},
                )

                logger.info("Database provisioning lock released.")

    except Exception as exc:
        logger.error(
            "Database provisioning failed. Error type: %s",
            type(exc).__name__,
        )

        raise RuntimeError(
            "Database provisioning failed. Check database connectivity, "
            "permissions, and migration configuration."
        ) from exc

    finally:
        if admin_engine is not None:
            admin_engine.dispose()


if __name__ == "__main__":
    from backend.core.logging_config import configure_logging

    configure_logging()
    provision_database()
