"""End-to-end test of production database provisioning on disposable resources.

This script requires a local DBA/superuser connection in DB_ADMIN_URL. It creates
short-lived PostgreSQL login roles and a fresh database, invokes the real
provision_database() function with APP_ENV=production, checks ownership and
least-privilege API access, then removes all temporary resources.

It never changes the existing application database.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"


def read_setting(name: str, file_values: dict[str, str | None]) -> str | None:
    return os.environ.get(name) or file_values.get(name)


def quote_identifier(engine, value: str) -> str:
    return engine.dialect.identifier_preparer.quote(value)


def quote_literal(connection, value: str) -> str:
    return connection.execute(
        text("SELECT quote_literal(:value)"), {"value": value}
    ).scalar_one()


def make_role_engine(
    base_url: URL,
    username: str,
    password: str,
    database: str,
):
    return create_engine(
        base_url.set(username=username, password=password, database=database),
        poolclass=NullPool,
        pool_pre_ping=True,
    )


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    file_values = dotenv_values(ENV_FILE)
    raw_admin_url = read_setting("DB_ADMIN_URL", file_values)
    raw_database_url = read_setting("DATABASE_URL", file_values)

    if not raw_admin_url or not raw_database_url:
        raise SystemExit("DB_ADMIN_URL and DATABASE_URL must be configured.")

    root_admin_url = make_url(raw_admin_url)
    base_database_url = make_url(raw_database_url)

    if root_admin_url.drivername != "postgresql+psycopg":
        raise SystemExit("DB_ADMIN_URL must use postgresql+psycopg.")
    if base_database_url.drivername != "postgresql+psycopg":
        raise SystemExit("DATABASE_URL must use postgresql+psycopg.")
    if not root_admin_url.username or not root_admin_url.database:
        raise SystemExit("DB_ADMIN_URL must include username and database.")

    suffix = uuid4().hex[:8]
    temporary_database = f"nexus_ai_provision_test_{suffix}"
    admin_role = f"nexus_ai_admin_test_{suffix}"
    migrator_role = f"nexus_ai_migrator_test_{suffix}"
    app_role = f"nexus_ai_app_test_{suffix}"

    passwords = {
        admin_role: secrets.token_urlsafe(36),
        migrator_role: secrets.token_urlsafe(36),
        app_role: secrets.token_urlsafe(36),
    }

    maintenance_database = root_admin_url.database
    original_environment = {
        name: os.environ.get(name)
        for name in (
            "APP_ENV",
            "DATABASE_URL",
            "DB_ADMIN_URL",
            "DB_MIGRATION_URL",
        )
    }

    root_engine = create_engine(
        root_admin_url,
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
        pool_pre_ping=True,
    )

    created_roles: list[str] = []
    maintenance_grant_added = False
    temporary_database_created = False
    app_engine = None
    migrator_engine = None

    try:
        print("Checking DBA connection...")
        with root_engine.connect() as connection:
            identity = connection.execute(
                text(
                    """
                    SELECT current_user, r.rolsuper
                    FROM pg_roles AS r
                    WHERE r.rolname = current_user
                    """
                )
            ).mappings().one()
            check(
                identity["rolsuper"],
                "This disposable bootstrap test requires a DBA superuser connection.",
            )
        print("DBA connection verified.")

        print("Creating temporary LOGIN roles...")
        with root_engine.begin() as connection:
            for role, createdb in (
                (admin_role, True),
                (migrator_role, False),
                (app_role, False),
            ):
                password_sql = quote_literal(connection, passwords[role])
                createdb_sql = "CREATEDB" if createdb else "NOCREATEDB"
                connection.exec_driver_sql(
                    f"""
                    CREATE ROLE {quote_identifier(root_engine, role)}
                    WITH LOGIN {createdb_sql} NOSUPERUSER NOCREATEROLE
                    NOINHERIT NOREPLICATION NOBYPASSRLS
                    CONNECTION LIMIT 5 PASSWORD {password_sql}
                    """
                )
                created_roles.append(role)

            connection.exec_driver_sql(
                f"GRANT CONNECT ON DATABASE "
                f"{quote_identifier(root_engine, maintenance_database)} "
                f"TO {quote_identifier(root_engine, admin_role)}"
            )
            maintenance_grant_added = True
        print("Temporary roles created.")

        admin_url = root_admin_url.set(
            username=admin_role,
            password=passwords[admin_role],
            database=maintenance_database,
        )
        migration_url = root_admin_url.set(
            username=migrator_role,
            password=passwords[migrator_role],
            database=temporary_database,
        )
        app_url = base_database_url.set(
            username=app_role,
            password=passwords[app_role],
            database=temporary_database,
        )

        # Environment variables override .env during the real provisioning call.
        os.environ["APP_ENV"] = "production"
        os.environ["DB_ADMIN_URL"] = admin_url.render_as_string(hide_password=False)
        os.environ["DB_MIGRATION_URL"] = migration_url.render_as_string(hide_password=False)
        os.environ["DATABASE_URL"] = app_url.render_as_string(hide_password=False)

        from backend.database.provision import provision_database

        print("Running the actual production provisioning function...")
        provision_database()
        temporary_database_created = True
        print("Production provisioning function completed.")

        # Inspect the provisioned database as DBA.
        target_admin_engine = create_engine(
            root_admin_url.set(database=temporary_database),
            poolclass=NullPool,
            pool_pre_ping=True,
        )
        try:
            with target_admin_engine.connect() as connection:
                database_owner = connection.execute(
                    text(
                        "SELECT pg_get_userbyid(datdba) FROM pg_database "
                        "WHERE datname = current_database()"
                    )
                ).scalar_one()
                check(database_owner == admin_role, "Temporary DB owner is not the admin role.")

                ownership = connection.execute(
                    text(
                        """
                        SELECT count(*) FILTER (
                            WHERE pg_get_userbyid(c.relowner) <> :migrator
                        ) AS incorrect_owner,
                        count(*) AS total_tables
                        FROM pg_class AS c
                        JOIN pg_namespace AS n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                        """
                    ),
                    {"migrator": migrator_role},
                ).mappings().one()
                check(ownership["total_tables"] > 0, "No tables were created by Alembic.")
                check(ownership["incorrect_owner"] == 0, "Some tables are not owned by migrator.")

                tables = inspect(target_admin_engine).get_table_names(schema="public")
                check("alembic_version" in tables, "Alembic version table is missing.")
                check("users" in tables, "Users table is missing after migrations.")
                version = connection.execute(
                    text("SELECT version_num FROM public.alembic_version")
                ).scalar_one()

            print(f"Verified {ownership['total_tables']} migration-owned tables.")
            print(f"Alembic version: {version}")
        finally:
            target_admin_engine.dispose()

        # Verify that the independent API login can connect and is restricted.
        app_engine = create_engine(app_url, poolclass=NullPool, pool_pre_ping=True)
        with app_engine.connect() as connection:
            actual_user = connection.execute(text("SELECT current_user")).scalar_one()
            check(actual_user == app_role, "DATABASE_URL did not authenticate as app role.")

            readiness_version = connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
            check(readiness_version == version, "App cannot read Alembic version table.")

            can_update_alembic = connection.execute(
                text(
                    "SELECT has_table_privilege(current_user, "
                    "'public.alembic_version', 'UPDATE')"
                )
            ).scalar_one()
            check(not can_update_alembic, "App can UPDATE alembic_version.")

        app_ddl_denied = False
        try:
            with app_engine.begin() as connection:
                connection.exec_driver_sql(
                    f"CREATE TABLE public.__app_ddl_probe_{suffix} (id INTEGER)"
                )
        except DBAPIError:
            app_ddl_denied = True
        check(app_ddl_denied, "App unexpectedly has permission to create tables.")
        print("Restricted API login verified.")

        # Verify the migrator is an independent login to the same DB.
        migrator_engine = make_role_engine(
            root_admin_url,
            migrator_role,
            passwords[migrator_role],
            temporary_database,
        )
        with migrator_engine.connect() as connection:
            check(
                connection.execute(text("SELECT current_user")).scalar_one() == migrator_role,
                "Migration URL did not authenticate as migrator.",
            )
        print("Independent migration login verified.")

        print("\nEND-TO-END PROVISIONING TEST PASSED.")

    finally:
        for engine in (app_engine, migrator_engine):
            if engine is not None:
                engine.dispose()

        cleanup_ok = True

        try:
            # The real provisioning function creates the target database.
            # Detect it even when provisioning raises partway through.
            with root_engine.connect() as connection:
                database_exists = connection.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :database"),
                    {"database": temporary_database},
                ).scalar_one_or_none()

                if database_exists:
                    connection.execute(
                        text(
                            """
                            SELECT pg_terminate_backend(pid)
                            FROM pg_stat_activity
                            WHERE datname = :database
                              AND pid <> pg_backend_pid()
                            """
                        ),
                        {"database": temporary_database},
                    )
                    connection.exec_driver_sql(
                        f"DROP DATABASE IF EXISTS "
                        f"{quote_identifier(root_engine, temporary_database)}"
                    )
                    print(f"Temporary database removed: {temporary_database}")
        except Exception as exc:
            cleanup_ok = False
            print(f"WARNING: Temporary database cleanup failed: {type(exc).__name__}")

        if maintenance_grant_added:
            try:
                with root_engine.connect() as connection:
                    connection.exec_driver_sql(
                        f"REVOKE CONNECT ON DATABASE "
                        f"{quote_identifier(root_engine, maintenance_database)} "
                        f"FROM {quote_identifier(root_engine, admin_role)}"
                    )
            except Exception as exc:
                cleanup_ok = False
                print(f"WARNING: Maintenance grant cleanup failed: {type(exc).__name__}")

        if created_roles and cleanup_ok:
            try:
                with root_engine.begin() as connection:
                    for role in reversed(created_roles):
                        connection.exec_driver_sql(
                            f"DROP ROLE IF EXISTS {quote_identifier(root_engine, role)}"
                        )
                print("Temporary login roles removed.")
            except Exception as exc:
                cleanup_ok = False
                print(f"WARNING: Temporary role cleanup failed: {type(exc).__name__}")

        for name, old_value in original_environment.items():
            if old_value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old_value

        root_engine.dispose()

        if cleanup_ok:
            print("Disposable provisioning test cleanup completed.")
        else:
            print(
                "WARNING: Cleanup incomplete. Inspect PostgreSQL before rerunning."
            )


if __name__ == "__main__":
    main()
