
import os

from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

from backend.core.cors import parse_cors_origins


SUPPORTED_ENVIRONMENTS = {
    "development",
    "test",
    "production",
}

ALLOWED_LOG_LEVELS = {
    "DEBUG",
    "INFO",
    "WARNING",
    "ERROR",
    "CRITICAL",
}

PLACEHOLDER_MARKERS = (
    "replace_with_",
    "your_",
    "change_me",
    "changeme",
    "placeholder",
)


@dataclass(frozen=True)
class RuntimeConfiguration:
    environment: str
    host: str
    port: int
    workers: int
    log_level: str


def _get_required(
    env: Mapping[str, str],
    name: str,
) -> str:
    value = env.get(name, "").strip()

    if not value:
        raise ValueError(f"{name} is required.")

    return value


def _reject_placeholder(
    name: str,
    value: str,
) -> None:
    normalized = value.strip().lower()

    if any(marker in normalized for marker in PLACEHOLDER_MARKERS):
        raise ValueError(
            f"{name} contains a placeholder value."
        )


def _get_positive_int(
    env: Mapping[str, str],
    name: str,
    default: int,
) -> int:
    raw_value = env.get(name, str(default)).strip()

    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(
            f"{name} must be a valid integer."
        ) from exc

    if value < 1:
        raise ValueError(
            f"{name} must be greater than zero."
        )

    return value


def _validate_web_url(
    name: str,
    value: str,
    production: bool,
    allow_path: bool = False,
) -> None:
    parsed = urlsplit(value)

    try:
        parsed.port
    except ValueError as exc:
        raise ValueError(
            f"{name} contains an invalid port."
        ) from exc

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (not allow_path and parsed.path not in {"", "/"})
    ):
        raise ValueError(
            f"{name} must be a valid HTTP or HTTPS URL."
        )

    if production and parsed.scheme != "https":
        raise ValueError(
            f"{name} must use HTTPS in production."
        )


def validate_runtime_configuration(
    environ: Mapping[str, str] | None = None,
    *,
    require_provisioning_credentials: bool = False,
) -> RuntimeConfiguration:
    """
    Validate application configuration without exposing secrets.

    Existing environment variables are read but never modified.

    Provisioning credentials are required separately when production
    startup is validating the database provisioning configuration.
    """

    env = os.environ if environ is None else environ

    # Runtime environment.
    environment = _get_required(env, "APP_ENV").lower()

    if environment not in SUPPORTED_ENVIRONMENTS:
        raise ValueError(
            "APP_ENV must be development, test, or production."
        )

    production = environment == "production"

    # NVIDIA API credentials.
    nvidia_api_key = _get_required(env, "NVIDIA_API_KEY")
    _reject_placeholder("NVIDIA_API_KEY", nvidia_api_key)

    # Database configuration.
    database_url = _get_required(env, "DATABASE_URL")
    _reject_placeholder("DATABASE_URL", database_url)

    try:
        parsed_database_url = make_url(database_url)
    except Exception as exc:
        raise ValueError(
            "DATABASE_URL is invalid."
        ) from exc

    if (
        parsed_database_url.drivername != "postgresql+psycopg"
        or not parsed_database_url.database
    ):
        raise ValueError(
            "DATABASE_URL must use postgresql+psycopg "
            "and specify a database."
        )

    # Reject example database credentials and hostnames.
    database_components = {
        "username": parsed_database_url.username,
        "password": parsed_database_url.password,
        "host": parsed_database_url.host,
        "database": parsed_database_url.database,
    }

    database_placeholders = {
        "db_user",
        "db_password",
        "db_host",
        "db_name",
    }

    for component in database_components.values():
        if component and component.lower() in database_placeholders:
            raise ValueError(
                "DATABASE_URL contains placeholder components."
            )

    # JWT configuration.
    jwt_secret = _get_required(env, "JWT_SECRET_KEY")
    _reject_placeholder("JWT_SECRET_KEY", jwt_secret)

    if len(jwt_secret.encode("utf-8")) < 32:
        raise ValueError(
            "JWT_SECRET_KEY must contain at least 32 bytes."
        )

    jwt_algorithm = env.get("JWT_ALGORITHM", "HS256").strip()

    if jwt_algorithm != "HS256":
        raise ValueError(
            "JWT_ALGORITHM must be HS256."
        )

    _get_positive_int(
        env,
        "JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
        30,
    )

    # Per-user rolling 24-hour token budget.
    _get_positive_int(
        env,
        "USER_DAILY_TOKEN_LIMIT",
        500000,
    )

    # NVIDIA provider URL.
    nvidia_base_url = env.get(
        "NVIDIA_BASE_URL",
        "https://integrate.api.nvidia.com/v1",
    ).strip()

    _validate_web_url(
        "NVIDIA_BASE_URL",
        nvidia_base_url,
        production,
        allow_path=True,
    )

    # Frontend URL.
    frontend_url = env.get(
        "FRONTEND_URL",
        "http://localhost:5173",
    ).strip()

    _validate_web_url(
        "FRONTEND_URL",
        frontend_url,
        production,
    )

    # CORS configuration.
    cors_origins = parse_cors_origins(
        env.get("CORS_ORIGINS")
    )

    if production and any(
        not origin.startswith("https://")
        for origin in cors_origins
    ):
        raise ValueError(
            "Every CORS origin must use HTTPS in production."
        )

    # Transactional email configuration.
    # Brevo's HTTPS API is preferred for hosted deployments. SMTP remains
    # available as a compatibility fallback for local/legacy environments.
    smtp_port = _get_positive_int(env, "SMTP_PORT", 587)

    if smtp_port != 587:
        raise ValueError(
            "SMTP_PORT must be 587 for the current "
            "STARTTLS implementation."
        )

    if production:
        brevo_api_key = env.get("BREVO_API_KEY", "").strip()

        if brevo_api_key:
            _reject_placeholder("BREVO_API_KEY", brevo_api_key)

            brevo_sender_email = _get_required(
                env,
                "BREVO_SENDER_EMAIL",
            )
            _reject_placeholder(
                "BREVO_SENDER_EMAIL",
                brevo_sender_email,
            )
        else:
            smtp_username = _get_required(env, "SMTP_USERNAME")
            smtp_password = _get_required(env, "SMTP_PASSWORD")

            sender_email = (
                env.get("SMTP_FROM_EMAIL", "").strip()
                or smtp_username
            )

            _reject_placeholder("SMTP_USERNAME", smtp_username)
            _reject_placeholder("SMTP_PASSWORD", smtp_password)
            _reject_placeholder("SMTP_FROM_EMAIL", sender_email)

    # Application server configuration.
    host = env.get("APP_HOST", "127.0.0.1").strip()

    if not host or any(character.isspace() for character in host):
        raise ValueError("APP_HOST must be a valid host.")

    port = _get_positive_int(env, "APP_PORT", 8000)

    if port > 65535:
        raise ValueError(
            "APP_PORT must be between 1 and 65535."
        )

    workers = _get_positive_int(env, "APP_WORKERS", 1)

    # Logging configuration.
    log_level = env.get("LOG_LEVEL", "INFO").strip().upper()

    if log_level not in ALLOWED_LOG_LEVELS:
        raise ValueError(
            "LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL."
        )

    # Production provisioning must use three distinct database accounts.
    # API runtime validation intentionally skips this because provisioning
    # credentials are removed before API workers start.
    if production and require_provisioning_credentials:
        migration_url = _get_required(env, "DB_MIGRATION_URL")
        admin_url = _get_required(env, "DB_ADMIN_URL")

        _reject_placeholder("DB_MIGRATION_URL", migration_url)
        _reject_placeholder("DB_ADMIN_URL", admin_url)

        try:
            parsed_migration_url = make_url(migration_url)
            parsed_admin_url = make_url(admin_url)
        except Exception as exc:
            raise ValueError(
                "A provisioning database URL is invalid."
            ) from exc

        for name, parsed_url in (
            ("DB_MIGRATION_URL", parsed_migration_url),
            ("DB_ADMIN_URL", parsed_admin_url),
        ):
            if (
                parsed_url.drivername != "postgresql+psycopg"
                or not parsed_url.database
                or not parsed_url.username
            ):
                raise ValueError(
                    f"{name} must use postgresql+psycopg "
                    "and specify a username and database."
                )

        if (
            parsed_migration_url.database
            != parsed_database_url.database
        ):
            raise ValueError(
                "DB_MIGRATION_URL must target the same database "
                "as DATABASE_URL."
            )

        # Validate that all three database accounts are present.
        database_username = parsed_database_url.username
        migration_username = parsed_migration_url.username
        admin_username = parsed_admin_url.username

        if (
            not database_username
            or not migration_username
            or not admin_username
        ):
            raise ValueError(
                "All three database URLs must specify a username."
            )

        usernames = {
            database_username.casefold(),
            migration_username.casefold(),
            admin_username.casefold(),
        }

        if len(usernames) != 3:
            raise ValueError(
                "DATABASE_URL, DB_MIGRATION_URL, and DB_ADMIN_URL "
                "must use three distinct database accounts in production."
            )

    return RuntimeConfiguration(
        environment=environment,
        host=host,
        port=port,
        workers=workers,
        log_level=log_level,
    )
