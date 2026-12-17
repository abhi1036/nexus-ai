import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.pool import NullPool


logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"
PROVISION_LOCK_KEY = 963852741
DATABASE_DRIVER = "postgresql+psycopg"


@dataclass(frozen=True)
class ProvisioningSettings:
    environment: str
    database_url: URL
    admin_url: URL
    migration_url: URL
    target_database: str
    app_role: str
    admin_role: str
    migration_role: str
    role_separation_enabled: bool


def _parse_url(name: str, value: str) -> URL:
    try:
        url = make_url(value)
    except Exception as exc:
        raise ValueError(f"{name} is invalid.") from exc

    if url.drivername != DATABASE_DRIVER or not url.database or not url.username:
        raise ValueError(
            f"{name} must use {DATABASE_DRIVER} and specify a username and database."
        )
    return url


def _build_provisioning_settings(
    environ: Mapping[str, str] | None = None,
) -> ProvisioningSettings:
    env = os.environ if environ is None else environ
    environment = env.get("APP_ENV", "development").strip().lower()

    database_raw = env.get("DATABASE_URL", "").strip()
    admin_raw = env.get("DB_ADMIN_URL", "").strip()
    migration_raw = env.get("DB_MIGRATION_URL", "").strip()

    if not database_raw:
        raise RuntimeError("DATABASE_URL is missing.")
    if not admin_raw:
        raise RuntimeError("DB_ADMIN_URL is missing.")
    if environment == "production" and not migration_raw:
        raise RuntimeError("DB_MIGRATION_URL is required in production.")

    database_url = _parse_url("DATABASE_URL", database_raw)
    admin_url = _parse_url("DB_ADMIN_URL", admin_raw)
    migration_url = _parse_url("DB_MIGRATION_URL", migration_raw or database_raw)

    target_database = database_url.database or ""
    app_role = database_url.username or ""
    admin_role = admin_url.username or ""
    migration_role = migration_url.username or ""

    if not target_database or not app_role or not admin_role or not migration_role:
        raise RuntimeError("All database URLs must include a username and database.")

    if migration_url.database != target_database:
        raise RuntimeError(
            "DB_MIGRATION_URL must target the same database as DATABASE_URL."
        )
    if admin_url.database == target_database:
        raise RuntimeError(
            "DB_ADMIN_URL must connect to a maintenance database, not the target database."
        )

    usernames = {
        (database_url.username or "").casefold(),
        (migration_url.username or "").casefold(),
        (admin_url.username or "").casefold(),
    }

    if environment == "production" and len(usernames) != 3:
        raise RuntimeError(
            "Production requires distinct DATABASE_URL, DB_MIGRATION_URL, "
            "and DB_ADMIN_URL accounts."
        )

    if len(usernames) == 1:
        role_separation_enabled = False
    elif len(usernames) == 3:
        role_separation_enabled = True
    else:
        raise RuntimeError(
            "Database role configuration is partial. Use three distinct accounts, "
            "or the same account for all three in local development."
        )

    return ProvisioningSettings(
        environment=environment,
        database_url=database_url,
        admin_url=admin_url,
        migration_url=migration_url,
        target_database=target_database,
        app_role=app_role,
        admin_role=admin_role,
        migration_role=migration_role,
        role_separation_enabled=role_separation_enabled,
    )


def _quote(connection, identifier: str) -> str:
    return connection.dialect.identifier_preparer.quote(identifier)


def _verify_login_roles(connection, settings: ProvisioningSettings) -> None:
    requirements = (
        (settings.admin_role, True),
        (settings.migration_role, False),
        (settings.app_role, False),
    )
    for role_name, needs_createdb in requirements:
        role = connection.execute(
            text(
                """
                SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
                       rolreplication, rolbypassrls
                FROM pg_roles WHERE rolname = :role_name
                """
            ),
            {"role_name": role_name},
        ).mappings().one_or_none()
        if role is None:
            raise RuntimeError(
                f"Required PostgreSQL role '{role_name}' does not exist. "
                "Create it using the one-time DBA bootstrap procedure."
            )
        if not role["rolcanlogin"]:
            raise RuntimeError(f"PostgreSQL role '{role_name}' must have LOGIN.")
        if any(role[key] for key in ("rolsuper", "rolcreaterole", "rolreplication", "rolbypassrls")):
            raise RuntimeError(f"PostgreSQL role '{role_name}' has excessive privileges.")
        if role["rolcreatedb"] != needs_createdb:
            expected = "CREATEDB" if needs_createdb else "NOCREATEDB"
            raise RuntimeError(f"PostgreSQL role '{role_name}' must have {expected}.")


def _ensure_database_exists(connection, settings: ProvisioningSettings) -> None:
    row = connection.execute(
        text(
            """
            SELECT pg_get_userbyid(datdba) AS owner
            FROM pg_database WHERE datname = :database_name
            """
        ),
        {"database_name": settings.target_database},
    ).mappings().one_or_none()

    if row:
        if settings.role_separation_enabled and row["owner"] != settings.admin_role:
            raise RuntimeError(
                f"Database '{settings.target_database}' is owned by '{row['owner']}', "
                f"not '{settings.admin_role}'. A DBA must transfer database ownership "
                "before role-separated provisioning."
            )
        logger.info("Database '%s' already exists.", settings.target_database)
        return

    database_name = _quote(connection, settings.target_database)
    if settings.role_separation_enabled:
        owner = _quote(connection, settings.admin_role)
        connection.exec_driver_sql(
            f"CREATE DATABASE {database_name} OWNER {owner}"
        )
    else:
        connection.exec_driver_sql(f"CREATE DATABASE {database_name}")
    logger.info("Database '%s' created.", settings.target_database)


def _configure_database_access(engine, settings: ProvisioningSettings) -> None:
    with engine.begin() as connection:
        current_user = connection.execute(text("SELECT current_user")).scalar_one()
        if current_user.casefold() != settings.admin_role.casefold():
            raise RuntimeError("DB_ADMIN_URL authenticated as an unexpected role.")

        owner = connection.execute(
            text(
                "SELECT pg_get_userbyid(datdba) FROM pg_database "
                "WHERE datname = current_database()"
            )
        ).scalar_one()
        if owner != settings.admin_role:
            raise RuntimeError(
                "The provisioning account must own the target database. "
                "A DBA must transfer database ownership first."
            )

        schema_owner = connection.execute(
            text(
                "SELECT pg_get_userbyid(nspowner) FROM pg_namespace "
                "WHERE nspname = 'public'"
            )
        ).scalar_one_or_none()
        if schema_owner not in {"pg_database_owner", settings.admin_role}:
            raise RuntimeError(
                "The public schema must be owned by pg_database_owner or the "
                "provisioning account. A DBA must correct schema ownership first."
            )

        database = _quote(connection, settings.target_database)
        migrator = _quote(connection, settings.migration_role)
        app = _quote(connection, settings.app_role)

        # Remove implicit PUBLIC access on this dedicated application database.
        connection.exec_driver_sql(
            f"REVOKE ALL PRIVILEGES ON DATABASE {database} FROM PUBLIC"
        )
        connection.exec_driver_sql(
            f"GRANT CONNECT ON DATABASE {database} TO {migrator}, {app}"
        )
        connection.exec_driver_sql("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        connection.exec_driver_sql(
            f"GRANT USAGE, CREATE ON SCHEMA public TO {migrator}"
        )
        connection.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {app}")


def _verify_migration_connection(engine, settings: ProvisioningSettings) -> None:
    with engine.connect() as connection:
        user, database = connection.execute(
            text("SELECT current_user, current_database()")
        ).one()
    if user.casefold() != settings.migration_role.casefold():
        raise RuntimeError("Migration engine did not authenticate as DB_MIGRATION_URL.")
    if database != settings.target_database:
        raise RuntimeError("Migration engine is connected to the wrong database.")


def _verify_table_ownership(engine, settings: ProvisioningSettings) -> None:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT c.relname, pg_get_userbyid(c.relowner) AS owner
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                ORDER BY c.relname
                """
            )
        ).mappings().all()

    incorrect = [row["relname"] for row in rows if row["owner"] != settings.migration_role]
    if incorrect:
        raise RuntimeError(
            "The migration role must own every existing public table. "
            f"Tables with a different owner: {', '.join(incorrect)}. "
            "Run the one-time DBA ownership transfer before provisioning."
        )


def _configure_default_privileges(engine, settings: ProvisioningSettings) -> None:
    app = engine.dialect.identifier_preparer.quote(settings.app_role)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app}"
        )
        connection.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            f"GRANT USAGE, SELECT ON SEQUENCES TO {app}"
        )


def _sync_application_privileges(engine, settings: ProvisioningSettings) -> None:
    with engine.begin() as connection:
        app = _quote(connection, settings.app_role)
        connection.exec_driver_sql(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app}"
        )
        connection.exec_driver_sql(
            f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}"
        )
        has_alembic = connection.execute(
            text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
        ).scalar_one()
        if has_alembic:
            connection.exec_driver_sql(
                f"REVOKE INSERT, UPDATE, DELETE ON TABLE public.alembic_version FROM {app}"
            )
            connection.exec_driver_sql(
                f"GRANT SELECT ON TABLE public.alembic_version TO {app}"
            )


def _verify_application_access(settings: ProvisioningSettings) -> None:
    engine = create_engine(
        settings.database_url,
        poolclass=NullPool,
        pool_pre_ping=True,
    )
    try:
        with engine.connect() as connection:
            user, database = connection.execute(
                text("SELECT current_user, current_database()")
            ).one()
            if user.casefold() != settings.app_role.casefold():
                raise RuntimeError("DATABASE_URL authenticated as an unexpected role.")
            if database != settings.target_database:
                raise RuntimeError("DATABASE_URL is connected to the wrong database.")

            flags = connection.execute(
                text(
                    "SELECT rolsuper, rolcreatedb, rolcreaterole, "
                    "rolreplication, rolbypassrls FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            ).one()
            if any(flags):
                raise RuntimeError("Application role has excessive PostgreSQL privileges.")

            privileges = connection.execute(
                text(
                    """
                    SELECT
                        has_database_privilege(current_user, current_database(), 'CONNECT'),
                        has_database_privilege(current_user, current_database(), 'CREATE'),
                        has_schema_privilege(current_user, 'public', 'USAGE'),
                        has_schema_privilege(current_user, 'public', 'CREATE')
                    """
                )
            ).one()
            can_connect, can_create_database, can_use_schema, can_create_schema = privileges
            if not can_connect or not can_use_schema:
                raise RuntimeError("Application role lacks CONNECT or schema USAGE.")
            if can_create_database or can_create_schema:
                raise RuntimeError("Application role has unexpected CREATE privileges.")

            tables = connection.execute(
                text(
                    """
                    SELECT c.relname FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                    """
                )
            ).scalars().all()
            for table in tables:
                rights = connection.execute(
                    text(
                        """
                        SELECT
                            has_table_privilege(current_user, :name, 'SELECT'),
                            has_table_privilege(current_user, :name, 'INSERT'),
                            has_table_privilege(current_user, :name, 'UPDATE'),
                            has_table_privilege(current_user, :name, 'DELETE')
                        """
                    ),
                    {"name": f"public.{table}"},
                ).one()
                if table == "alembic_version":
                    if not rights[0] or any(rights[1:]):
                        raise RuntimeError(
                            "Application role must have SELECT only on alembic_version."
                        )
                elif not all(rights):
                    raise RuntimeError(
                        f"Application role lacks DML privileges on '{table}'."
                    )

            sequences = connection.execute(
                text(
                    """
                    SELECT c.relname FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relkind = 'S'
                    """
                )
            ).scalars().all()
            for sequence in sequences:
                allowed = connection.execute(
                    text(
                        "SELECT has_sequence_privilege(current_user, :name, 'USAGE')"
                    ),
                    {"name": f"public.{sequence}"},
                ).scalar_one()
                if not allowed:
                    raise RuntimeError(
                        f"Application role lacks USAGE on sequence '{sequence}'."
                    )
    finally:
        engine.dispose()


def provision_database() -> None:
    """Provision PostgreSQL and apply Alembic migrations under one lock."""
    load_dotenv(dotenv_path=ENV_FILE, override=False)
    settings = _build_provisioning_settings()

    logger.info("Starting database provisioning for '%s'.", settings.target_database)

    admin_engine = None
    target_admin_engine = None
    migration_engine = None

    try:
        admin_engine = create_engine(
            settings.admin_url,
            pool_pre_ping=True,
            isolation_level="AUTOCOMMIT",
            poolclass=NullPool,
        )

        with admin_engine.connect() as lock_connection:
            lock_connection.execute(
                text("SELECT pg_advisory_lock(:lock_key)"),
                {"lock_key": PROVISION_LOCK_KEY},
            )
            logger.info("Database provisioning lock acquired.")

            try:
                if settings.role_separation_enabled:
                    _verify_login_roles(lock_connection, settings)

                _ensure_database_exists(lock_connection, settings)

                if settings.role_separation_enabled:
                    target_admin_engine = create_engine(
                        settings.admin_url.set(database=settings.target_database),
                        pool_pre_ping=True,
                        poolclass=NullPool,
                    )
                    _configure_database_access(target_admin_engine, settings)

                    from backend.database.migration_connection import create_migration_engine

                    migration_engine = create_migration_engine()
                    _verify_migration_connection(migration_engine, settings)
                    _verify_table_ownership(migration_engine, settings)
                    _configure_default_privileges(migration_engine, settings)
                    _sync_application_privileges(migration_engine, settings)

                alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
                logger.info("Applying database migrations...")
                command.upgrade(alembic_config, "head")

                if settings.role_separation_enabled:
                    _verify_table_ownership(migration_engine, settings)
                    _sync_application_privileges(migration_engine, settings)
                    _verify_application_access(settings)

                logger.info("Database provisioning and migrations completed successfully.")
            finally:
                lock_connection.execute(
                    text("SELECT pg_advisory_unlock(:lock_key)"),
                    {"lock_key": PROVISION_LOCK_KEY},
                )
                logger.info("Database provisioning lock released.")

    except Exception as exc:
        logger.error(
            "Database provisioning failed. Error type: %s",
            type(exc).__name__,
        )
        raise RuntimeError(
            "Database provisioning failed. Check database connectivity, "
            "role configuration, ownership, permissions, and migrations."
        ) from exc
    finally:
        for engine in (migration_engine, target_admin_engine, admin_engine):
            if engine is not None:
                engine.dispose()


if __name__ == "__main__":
    from backend.core.logging_config import configure_logging

    configure_logging()
    provision_database()
