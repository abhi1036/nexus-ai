import pytest

from backend.database.provision import _build_provisioning_settings


def base_config(**overrides):
    config = {
        "APP_ENV": "development",
        "DATABASE_URL": "postgresql+psycopg://postgres:pw@localhost:5432/nexus_ai",
        "DB_ADMIN_URL": "postgresql+psycopg://postgres:pw@localhost:5432/postgres",
    }
    config.update(overrides)
    return config


def production_config(**overrides):
    config = {
        "APP_ENV": "production",
        "DATABASE_URL": "postgresql+psycopg://nexus_ai_app:pw@db:5432/nexus_ai",
        "DB_MIGRATION_URL": "postgresql+psycopg://nexus_ai_migrator:pw@db:5432/nexus_ai",
        "DB_ADMIN_URL": "postgresql+psycopg://nexus_ai_admin:pw@db:5432/postgres",
    }
    config.update(overrides)
    return config


def test_development_can_use_existing_single_database_account():
    settings = _build_provisioning_settings(base_config())

    assert settings.target_database == "nexus_ai"
    assert settings.role_separation_enabled is False
    assert settings.app_role == "postgres"
    assert settings.migration_role == "postgres"
    assert settings.admin_role == "postgres"


def test_production_enables_three_distinct_database_roles():
    settings = _build_provisioning_settings(production_config())

    assert settings.role_separation_enabled is True
    assert settings.app_role == "nexus_ai_app"
    assert settings.migration_role == "nexus_ai_migrator"
    assert settings.admin_role == "nexus_ai_admin"


def test_production_requires_migration_url():
    config = production_config()
    config.pop("DB_MIGRATION_URL")

    with pytest.raises(RuntimeError, match="DB_MIGRATION_URL is required"):
        _build_provisioning_settings(config)


def test_migration_url_must_target_application_database():
    config = production_config(
        DB_MIGRATION_URL=(
            "postgresql+psycopg://nexus_ai_migrator:pw@db:5432/other_db"
        )
    )

    with pytest.raises(RuntimeError, match="same database"):
        _build_provisioning_settings(config)


def test_partial_role_separation_is_rejected():
    config = base_config(
        DB_MIGRATION_URL=(
            "postgresql+psycopg://nexus_ai_migrator:pw@localhost:5432/nexus_ai"
        )
    )

    with pytest.raises(RuntimeError, match="partial"):
        _build_provisioning_settings(config)


def test_admin_url_cannot_target_application_database():
    config = production_config(
        DB_ADMIN_URL=(
            "postgresql+psycopg://nexus_ai_admin:pw@db:5432/nexus_ai"
        )
    )

    with pytest.raises(RuntimeError, match="maintenance database"):
        _build_provisioning_settings(config)


def test_production_rejects_shared_role_names():
    config = production_config(
        DB_MIGRATION_URL=(
            "postgresql+psycopg://nexus_ai_app:pw@db:5432/nexus_ai"
        )
    )

    with pytest.raises(RuntimeError, match="distinct"):
        _build_provisioning_settings(config)


def test_invalid_database_driver_is_rejected():
    config = base_config(DATABASE_URL="sqlite:///nexus_ai.db")

    with pytest.raises(ValueError, match=r"postgresql\+psycopg"):
        _build_provisioning_settings(config)
