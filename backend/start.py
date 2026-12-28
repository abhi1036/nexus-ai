import logging
import os
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv

from backend.core.config_validation import validate_runtime_configuration
from backend.core.logging_config import configure_logging
from backend.database.provision import ENV_FILE


logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def apply_database_migrations() -> None:
    """Apply pending Alembic migrations using DB_MIGRATION_URL.

    This intentionally does not run database provisioning: production
    deployments use pre-created, least-privilege PostgreSQL roles, and
    Render Free does not provide an interactive shell for manual migrations.
    """

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    logger.info("Applying database migrations...")
    command.upgrade(alembic_config, "head")
    logger.info("Database migrations are up to date.")


def main() -> None:
    # Operating-system environment variables take priority over a local .env.
    load_dotenv(dotenv_path=ENV_FILE, override=False)
    configure_logging()

    # Provisioning/admin credentials are not required for application startup.
    runtime_config = validate_runtime_configuration()

    logger.info(
        "Runtime configuration validated for environment: %s",
        runtime_config.environment,
    )

    # Alembic's env.py uses the dedicated DB_MIGRATION_URL in production.
    # In development it may fall back to DATABASE_URL.
    apply_database_migrations()

    # The API process does not need migration credentials after startup.
    os.environ.pop("DB_ADMIN_URL", None)
    os.environ.pop("DB_MIGRATION_URL", None)

    logger.info(
        "Starting Nexus AI API on %s:%s with %s worker(s).",
        runtime_config.host,
        runtime_config.port,
        runtime_config.workers,
    )

    uvicorn.run(
        "backend.main:app",
        host=runtime_config.host,
        port=runtime_config.port,
        workers=runtime_config.workers,
        reload=False,
    )


if __name__ == "__main__":
    main()
