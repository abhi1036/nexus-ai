from types import SimpleNamespace

import pytest

from backend import start


def test_startup_runs_migrations_before_starting_api(monkeypatch):
    calls = []

    monkeypatch.setattr(start, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(start, "configure_logging", lambda: None)
    monkeypatch.setattr(
        start,
        "validate_runtime_configuration",
        lambda: SimpleNamespace(
            environment="production",
            host="0.0.0.0",
            port=10000,
            workers=1,
        ),
    )
    monkeypatch.setattr(
        start,
        "apply_database_migrations",
        lambda: calls.append("migrate"),
    )
    monkeypatch.setattr(
        start.uvicorn,
        "run",
        lambda *args, **kwargs: calls.append("api"),
    )
    monkeypatch.setenv("DB_MIGRATION_URL", "postgresql+psycopg://migrator:test@db.example/postgres")
    monkeypatch.setenv("DB_ADMIN_URL", "postgresql+psycopg://admin:test@db.example/postgres")

    start.main()

    assert calls == ["migrate", "api"]
    assert "DB_MIGRATION_URL" not in __import__("os").environ
    assert "DB_ADMIN_URL" not in __import__("os").environ


def test_startup_does_not_start_api_when_migration_fails(monkeypatch):
    api_started = False

    monkeypatch.setattr(start, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(start, "configure_logging", lambda: None)
    monkeypatch.setattr(
        start,
        "validate_runtime_configuration",
        lambda: SimpleNamespace(
            environment="production",
            host="0.0.0.0",
            port=10000,
            workers=1,
        ),
    )
    monkeypatch.setattr(
        start,
        "apply_database_migrations",
        lambda: (_ for _ in ()).throw(RuntimeError("migration failed")),
    )

    def fake_uvicorn(*args, **kwargs):
        nonlocal api_started
        api_started = True

    monkeypatch.setattr(start.uvicorn, "run", fake_uvicorn)

    with pytest.raises(RuntimeError, match="migration failed"):
        start.main()

    assert api_started is False


def test_apply_database_migrations_calls_alembic_upgrade(monkeypatch):
    captured = {}

    def fake_upgrade(config, revision):
        captured["config"] = config
        captured["revision"] = revision

    monkeypatch.setattr(start.command, "upgrade", fake_upgrade)

    start.apply_database_migrations()

    assert captured["revision"] == "head"
    assert captured["config"].config_file_name.endswith("alembic.ini")
