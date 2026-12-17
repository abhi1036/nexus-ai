
import logging
import os

import uvicorn
from dotenv import load_dotenv

from backend.core.logging_config import configure_logging
from backend.database.provision import ENV_FILE, provision_database


logger = logging.getLogger(__name__)


def main() -> None:
    # Operating-system environment variables take priority.
    load_dotenv(dotenv_path=ENV_FILE, override=False)

    configure_logging()

    logger.info("Starting Nexus AI database provisioning...")

    provision_database()

    # API workers do not need administrative DB credentials.
    os.environ.pop("DB_ADMIN_URL", None)

    host = os.getenv("APP_HOST", "127.0.0.1")
    port = int(os.getenv("APP_PORT", "8000"))
    workers = int(os.getenv("APP_WORKERS", "1"))

    if not 1 <= port <= 65535:
        raise ValueError("APP_PORT must be between 1 and 65535.")

    if workers < 1:
        raise ValueError("APP_WORKERS must be at least 1.")

    logger.info(
        "Starting Nexus AI API on %s:%s with %s worker(s).",
        host,
        port,
        workers,
    )

    uvicorn.run(
        "backend.main:app",
        host=host,
        port=port,
        workers=workers,
        reload=False,
    )


if __name__ == "__main__":
    main()
