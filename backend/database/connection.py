
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker


logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

# Environment variables take precedence over .env.
load_dotenv(dotenv_path=ENV_FILE, override=False)

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing.")

try:
    parsed_database_url = make_url(DATABASE_URL)

except Exception as exc:
    raise RuntimeError("DATABASE_URL is invalid.") from exc

if parsed_database_url.drivername != "postgresql+psycopg":
    raise RuntimeError(
        "DATABASE_URL must use the postgresql+psycopg driver."
    )

if not parsed_database_url.database:
    raise RuntimeError("DATABASE_URL must specify a database name.")


def get_positive_int(name: str, default: int) -> int:
    """Read and validate a positive integer environment setting."""

    raw_value = os.getenv(name, str(default))

    try:
        value = int(raw_value)

    except ValueError as exc:
        raise ValueError(
            f"{name} must be a valid integer."
        ) from exc

    if value < 1:
        raise ValueError(f"{name} must be greater than zero.")

    return value


POOL_SIZE = get_positive_int("DB_POOL_SIZE", 5)
MAX_OVERFLOW = get_positive_int("DB_MAX_OVERFLOW", 5)
POOL_TIMEOUT = get_positive_int("DB_POOL_TIMEOUT", 10)
POOL_RECYCLE = get_positive_int("DB_POOL_RECYCLE", 1800)
CONNECT_TIMEOUT = get_positive_int("DB_CONNECT_TIMEOUT", 5)


engine = create_engine(
    DATABASE_URL,
    pool_size=POOL_SIZE,
    max_overflow=MAX_OVERFLOW,
    pool_timeout=POOL_TIMEOUT,
    pool_recycle=POOL_RECYCLE,
    pool_pre_ping=True,
    pool_use_lifo=True,
    connect_args={
        "connect_timeout": CONNECT_TIMEOUT,
    },
    echo=False,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=True,
)


def get_db():
    """Provide a database session and always close it."""

    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()


logger.info(
    "Database engine configured. Pool size: %s, max overflow: %s.",
    POOL_SIZE,
    MAX_OVERFLOW,
)


def get_session_factory():
    """Provide the configured SQLAlchemy session factory."""
    return SessionLocal
