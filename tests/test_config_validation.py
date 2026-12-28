import pytest

from backend.core.config_validation import (
    validate_runtime_configuration,
)
from fastapi.testclient import TestClient

def valid_config(**overrides):
    config = {
        "APP_ENV": "development",
        "DATABASE_URL": (
            "postgresql+psycopg://app:password@localhost:5432/nexus"
        ),
        "NVIDIA_API_KEY": "nvapi-test-key",
        "JWT_SECRET_KEY": "a-secure-test-secret-that-is-at-least-32-bytes",
        "JWT_ALGORITHM": "HS256",
        "JWT_ACCESS_TOKEN_EXPIRE_MINUTES": "30",
        "NVIDIA_BASE_URL": "https://integrate.api.nvidia.com/v1",
        "FRONTEND_URL": "http://localhost:5173",
        "CORS_ORIGINS": "http://localhost:5173",
        "SMTP_PORT": "587",
        "APP_HOST": "127.0.0.1",
        "APP_PORT": "8000",
        "APP_WORKERS": "1",
        "LOG_LEVEL": "INFO",
    }

    config.update(overrides)
    return config


def test_valid_development_configuration():
    result = validate_runtime_configuration(valid_config())

    assert result.environment == "development"
    assert result.host == "127.0.0.1"
    assert result.port == 8000
    assert result.workers == 1
    assert result.log_level == "INFO"


def test_valid_production_configuration():
    result = validate_runtime_configuration(
        production_config(),
        require_provisioning_credentials=True,
    )

    assert result.environment == "production"

    assert result.environment == "production"

@pytest.mark.parametrize(
    "setting",
    ["DB_ADMIN_URL", "DB_MIGRATION_URL"],
)
def test_production_requires_provisioning_urls(setting):
    config = production_config()
    config.pop(setting)

    with pytest.raises(ValueError, match=setting):
        validate_runtime_configuration(
            config,
            require_provisioning_credentials=True,
        )


def test_production_rejects_shared_database_accounts():
    config = production_config(
        DB_MIGRATION_URL=(
            "postgresql+psycopg://app:password"
            "@localhost:5432/nexus"
        )
    )

    with pytest.raises(ValueError, match="distinct"):
        validate_runtime_configuration(
            config,
            require_provisioning_credentials=True,
        )


def test_production_requires_migration_url_for_same_database():
    config = production_config(
        DB_MIGRATION_URL=(
            "postgresql+psycopg://migrator:password"
            "@localhost:5432/another_database"
        )
    )

    with pytest.raises(ValueError, match="same database"):
        validate_runtime_configuration(
            config,
            require_provisioning_credentials=True,
        )


def test_production_api_runtime_does_not_require_admin_credentials():
    config = production_config()
    config.pop("DB_ADMIN_URL")
    config.pop("DB_MIGRATION_URL")

    result = validate_runtime_configuration(config)

    assert result.environment == "production"


@pytest.mark.parametrize(
    "overrides",
    [
        {"APP_ENV": "staging"},
        {"NVIDIA_API_KEY": "replace_with_your_key"},
        {"JWT_SECRET_KEY": "short"},
        {"JWT_SECRET_KEY": "replace_with_a_random_secret_at_least_32_bytes"},
        {"JWT_ALGORITHM": "none"},
        {"DATABASE_URL": "sqlite:///test.db"},
        {"APP_PORT": "not-a-number"},
        {"APP_PORT": "70000"},
        {"APP_WORKERS": "0"},
        {"LOG_LEVEL": "INVALID"},
        {"NVIDIA_BASE_URL": "ftp://provider.example.com"},
        {"FRONTEND_URL": "not-a-url"},
        {"SMTP_PORT": "465"},
    ],
)
def test_invalid_configuration_is_rejected(overrides):
    with pytest.raises(ValueError):
        validate_runtime_configuration(valid_config(**overrides))


def test_production_requires_https_frontend():
    config = valid_config(
        APP_ENV="production",
        SMTP_USERNAME="mailer@example.com",
        SMTP_PASSWORD="secure-mail-password",
        SMTP_FROM_EMAIL="mailer@example.com",
    )

    with pytest.raises(ValueError, match="HTTPS"):
        validate_runtime_configuration(config)


def test_production_rejects_http_cors_origins():
    config = valid_config(
        APP_ENV="production",
        FRONTEND_URL="https://app.example.com",
        CORS_ORIGINS="http://app.example.com",
        SMTP_USERNAME="mailer@example.com",
        SMTP_PASSWORD="secure-mail-password",
        SMTP_FROM_EMAIL="mailer@example.com",
    )

    with pytest.raises(ValueError, match="CORS"):
        validate_runtime_configuration(config)


def test_production_requires_smtp_credentials():
    config = valid_config(
        APP_ENV="production",
        FRONTEND_URL="https://app.example.com",
        CORS_ORIGINS="https://app.example.com",
    )

    with pytest.raises(ValueError, match="SMTP_USERNAME"):
        validate_runtime_configuration(config)



def test_production_accepts_brevo_without_smtp_credentials():
    config = valid_config(
        APP_ENV="production",
        FRONTEND_URL="https://app.example.com",
        CORS_ORIGINS="https://app.example.com",
        BREVO_API_KEY="brevo-test-api-key",
        BREVO_SENDER_EMAIL="noreply@example.com",
        BREVO_SENDER_NAME="Nexus AI",
    )

    result = validate_runtime_configuration(config)
    assert result.environment == "production"


def test_production_requires_brevo_sender_email():
    config = valid_config(
        APP_ENV="production",
        FRONTEND_URL="https://app.example.com",
        CORS_ORIGINS="https://app.example.com",
        BREVO_API_KEY="brevo-test-api-key",
    )

    with pytest.raises(ValueError, match="BREVO_SENDER_EMAIL"):
        validate_runtime_configuration(config)


def test_production_rejects_placeholder_brevo_api_key():
    config = valid_config(
        APP_ENV="production",
        FRONTEND_URL="https://app.example.com",
        CORS_ORIGINS="https://app.example.com",
        BREVO_API_KEY="replace_with_brevo_key",
        BREVO_SENDER_EMAIL="noreply@example.com",
    )

    with pytest.raises(ValueError, match="BREVO_API_KEY"):
        validate_runtime_configuration(config)

def test_invalid_database_url_is_rejected():
    config = valid_config(
        DATABASE_URL="not-a-valid-database-url",
    )

    with pytest.raises(ValueError, match="DATABASE_URL"):
        validate_runtime_configuration(config)

def test_invalid_runtime_configuration_prevents_app_startup(
    monkeypatch,
):
    from backend.main import app

    monkeypatch.setenv("APP_ENV", "development")

    monkeypatch.setenv(
        "NVIDIA_API_KEY",
        "replace_with_your_nvidia_api_key",
    )

    with pytest.raises(ValueError, match="NVIDIA_API_KEY"):
        with TestClient(app):
            pass


def test_app_environment_is_required():
    config = valid_config()
    config.pop("APP_ENV")

    with pytest.raises(ValueError, match="APP_ENV"):
        validate_runtime_configuration(config)


def test_database_url_rejects_example_placeholders():
    config = valid_config(
        DATABASE_URL=(
            "postgresql+psycopg://DB_USER:DB_PASSWORD"
            "@DB_HOST:5432/DB_NAME"
        )
    )

    with pytest.raises(ValueError, match="placeholder"):
        validate_runtime_configuration(config)

def production_config(**overrides):
    config = valid_config(
        APP_ENV="production",
        DB_MIGRATION_URL=(
            "postgresql+psycopg://migrator:password"
            "@localhost:5432/nexus"
        ),
        DB_ADMIN_URL=(
            "postgresql+psycopg://admin:password"
            "@localhost:5432/postgres"
        ),
        FRONTEND_URL="https://app.example.com",
        CORS_ORIGINS="https://app.example.com",
        SMTP_USERNAME="mailer@example.com",
        SMTP_PASSWORD="secure-mail-password",
        SMTP_FROM_EMAIL="mailer@example.com",
    )

    config.update(overrides)
    return config