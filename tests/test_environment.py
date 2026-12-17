import os

from backend.core.environment import load_app_environment


def test_app_environment_excludes_admin_database_url(
    tmp_path,
    monkeypatch,
):
    env_file = tmp_path / ".env"

    env_file.write_text(
        "DATABASE_URL=postgresql+psycopg://app:password@localhost:5432/nexus\n"
        "DB_ADMIN_URL=postgresql+psycopg://admin:password@localhost:5432/postgres\n"
        "LOG_LEVEL=INFO\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    monkeypatch.setenv("DB_ADMIN_URL", "sensitive-admin-connection")

    load_app_environment(env_file)

    assert os.environ["DATABASE_URL"].startswith(
        "postgresql+psycopg://app:"
    )
    assert os.environ["LOG_LEVEL"] == "INFO"
    assert "DB_ADMIN_URL" not in os.environ


def test_app_environment_preserves_existing_environment_values(
    tmp_path,
    monkeypatch,
):
    env_file = tmp_path / ".env"

    env_file.write_text(
        "LOG_LEVEL=INFO\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    load_app_environment(env_file)

    assert os.environ["LOG_LEVEL"] == "DEBUG"