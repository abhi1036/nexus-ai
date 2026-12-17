import logging
import os

import uvicorn
from dotenv import load_dotenv

from backend.core.config_validation import (
    validate_runtime_configuration,
)
from backend.core.logging_config import configure_logging
from backend.database.provision import ENV_FILE, provision_database


logger = logging.getLogger(__name__)


def main() -> None:
    # Operating-system environment variables take priority.
    load_dotenv(dotenv_path=ENV_FILE, override=False)

    configure_logging()

    # Validate settings before provisioning or starting the API.
    runtime_config = validate_runtime_configuration(
        require_provisioning_credentials=True,
    )

    logger.info(
        "Runtime configuration validated for environment: %s",
        runtime_config.environment,
    )

    logger.info("Starting Nexus AI database provisioning...")

    provision_database()

    # API workers do not need administrative DB credentials.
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