import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from backend.api.models import router as models_router
from backend.api.chat import router as chat_router
from backend.api.sessions import router as sessions_router
from backend.api.auth import router as auth_router
from backend.api.usage import router as usage_router
from backend.core.config_validation import (
    validate_runtime_configuration,
)
from backend.core.cors import get_cors_origins
from backend.core.logging_config import configure_logging
from backend.database.connection import engine
from backend.users.client_ip import get_trusted_proxy_ips
from backend.workers.cleanup import cleanup_worker


configure_logging()
logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = Config(str(PROJECT_ROOT / "alembic.ini"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application startup and background worker shutdown."""

    # Validate application configuration before starting services.
    runtime_config = validate_runtime_configuration()

    logger.info(
        "Runtime configuration validated for environment: %s",
        runtime_config.environment,
    )

    # Validate trusted proxy configuration.
    trusted_proxy_ips = get_trusted_proxy_ips()

    logger.info(
        "Trusted proxy configuration validated. Configured proxies: %s",
        len(trusted_proxy_ips),
    )

    stop_event = threading.Event()
    cleanup_task = None

    if not getattr(app.state, "disable_background_workers", False):
        cleanup_task = asyncio.create_task(
            cleanup_worker(stop_event),
            name="nexus-ai-cleanup-worker",
        )

        logger.info("Background cleanup worker scheduled.")

    else:
        logger.info(
            "Background workers disabled for this application instance."
        )

    logger.info("Nexus AI application started.")

    try:
        yield

    finally:
        logger.info("Shutting down Nexus AI application.")

        if cleanup_task is not None:
            stop_event.set()
            await cleanup_task

        logger.info("Nexus AI application shut down.")


app = FastAPI(
    title="Nexus AI",
    description="Multi-model intelligent AI platform",
    version="0.1.0",
    lifespan=lifespan,
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=[
        "GET",
        "HEAD",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
    ],
    allow_headers=[
        "Authorization",
        "Content-Type",
    ],
    expose_headers=["Retry-After"],
    max_age=600,
)


app.include_router(models_router, prefix="/api")
app.include_router(chat_router, prefix="/api")
app.include_router(sessions_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(usage_router, prefix="/api")


@app.get("/")
def root():
    return {
        "application": "Nexus AI",
        "version": "0.1.0",
        "status": "running",
    }


@app.get("/health/live")
def liveness_check():
    return {
        "status": "alive",
        "service": "Nexus AI Backend",
    }


@app.get("/health/ready")
def readiness_check():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

            migration_context = MigrationContext.configure(connection)
            current_heads = set(migration_context.get_current_heads())

        script_directory = ScriptDirectory.from_config(ALEMBIC_CONFIG)
        expected_heads = set(script_directory.get_heads())

        if current_heads != expected_heads:
            logger.warning(
                "Database migrations are not current. "
                "Current heads: %s; expected heads: %s",
                current_heads,
                expected_heads,
            )

            raise HTTPException(
                status_code=503,
                detail={
                    "status": "not_ready",
                    "reason": "Database migrations are not up to date.",
                },
            )

        return {
            "status": "ready",
            "service": "Nexus AI Backend",
            "database": "connected",
            "migrations": "up_to_date",
        }

    except HTTPException:
        raise

    except Exception:
        logger.exception("Nexus AI readiness check failed.")

        raise HTTPException(
            status_code=503,
            detail={
                "status": "not_ready",
                "reason": "Database connection or migration check failed.",
            },
        )


@app.get("/health")
def health_check():
    return liveness_check()