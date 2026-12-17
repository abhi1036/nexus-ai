
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.pool import NullPool


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"


def get_migration_database_url() -> URL:
    """Return the dedicated migration URL, with a development fallback."""

    load_dotenv(dotenv_path=ENV_FILE, override=False)

    environment = os.getenv("APP_ENV", "development").strip().lower()
    migration_url = os.getenv("DB_MIGRATION_URL")

    if not migration_url:
        if environment == "production":
            raise RuntimeError(
                "DB_MIGRATION_URL is required in production."
            )

        migration_url = os.getenv("DATABASE_URL")

    if not migration_url:
        raise RuntimeError(
            "DB_MIGRATION_URL or DATABASE_URL is missing."
        )

    try:
        parsed_url = make_url(migration_url)
    except Exception as exc:
        raise RuntimeError(
            "Database migration URL is invalid."
        ) from exc

    if (
        parsed_url.drivername != "postgresql+psycopg"
        or not parsed_url.database
    ):
        raise RuntimeError(
            "Migration URL must use postgresql+psycopg "
            "and specify a database."
        )

    return parsed_url


def create_migration_engine():
    """Create a dedicated, non-pooled SQLAlchemy migration engine."""

    raw_timeout = os.getenv("DB_CONNECT_TIMEOUT", "5")

    try:
        connect_timeout = int(raw_timeout)
    except ValueError as exc:
        raise ValueError(
            "DB_CONNECT_TIMEOUT must be a valid integer."
        ) from exc

    if connect_timeout < 1:
        raise ValueError(
            "DB_CONNECT_TIMEOUT must be greater than zero."
        )

    return create_engine(
        get_migration_database_url(),
        poolclass=NullPool,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": connect_timeout,
        },
        echo=False,
    )
