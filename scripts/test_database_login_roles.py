"""Verify three independent PostgreSQL LOGIN roles on disposable databases.

The script does not modify the application's nexus_ai database. It creates
short-lived test roles and disposable databases, restores a supplied backup,
checks admin/migrator/app permissions using independent LOGIN connections,
and removes its temporary resources.

Run from the repository root:
    python scripts/test_database_login_roles.py
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"
BACKUP_FILE = PROJECT_ROOT / "backups" / "nexus_ai_20261217_234826.dump"

file_values = dotenv_values(ENV_FILE)


def get_setting(name: str) -> str | None:
    """Read an environment setting, preferring the process environment."""
    return os.environ.get(name) or file_values.get(name)


database_url_raw = get_setting("DATABASE_URL")
admin_url_raw = get_setting("DB_ADMIN_URL")

if not database_url_raw or not admin_url_raw:
    raise SystemExit("ERROR: DATABASE_URL or DB_ADMIN_URL is missing.")

try:
    database_url = make_url(database_url_raw)
    admin_url = make_url(admin_url_raw)
except Exception as exc:
    raise SystemExit("ERROR: A database connection URL is invalid.") from exc

if database_url.drivername != "postgresql+psycopg":
    raise SystemExit("ERROR: DATABASE_URL must use postgresql+psycopg.")

if admin_url.drivername != "postgresql+psycopg":
    raise SystemExit("ERROR: DB_ADMIN_URL must use postgresql+psycopg.")

if not database_url.database:
    raise SystemExit("ERROR: DATABASE_URL has no database name.")

if not admin_url.username or not admin_url.database:
    raise SystemExit("ERROR: DB_ADMIN_URL must specify a username and database.")

if not BACKUP_FILE.is_file():
    raise SystemExit(f"ERROR: Backup not found: {BACKUP_FILE}")

if not shutil.which("pg_restore"):
    raise SystemExit("ERROR: pg_restore was not found in PATH.")

maintenance_database = admin_url.database
suffix = uuid4().hex[:8]

temp_db = f"nexus_ai_login_test_{suffix}"
admin_probe_db = f"nexus_ai_admin_probe_{suffix}"

admin_role = f"nexus_ai_admin_test_{suffix}"
migrator_role = f"nexus_ai_migrator_test_{suffix}"
app_role = f"nexus_ai_app_test_{suffix}"

# Temporary passwords exist only in process memory. They are never printed
# or written to .env or another file.
role_passwords = {
    admin_role: secrets.token_urlsafe(36),
    migrator_role: secrets.token_urlsafe(36),
    app_role: secrets.token_urlsafe(36),
}

created_roles: list[str] = []
created_database = False
admin_probe_created = False
maintenance_connect_granted = False

admin_engine = create_engine(
    admin_url,
    isolation_level="AUTOCOMMIT",
    poolclass=NullPool,
    pool_pre_ping=True,
)

identifier = admin_engine.dialect.identifier_preparer.quote

admin_probe_engine = None
admin_login_engine = None
migration_engine = None
app_engine = None
restore_engine = None


def check(condition: object, message: str) -> None:
    """Raise a clear error when an expected permission is missing."""
    if not condition:
        raise RuntimeError(message)


def postgres_environment(url: URL, database: str) -> dict[str, str]:
    """Build libpq environment variables without exposing URL passwords."""
    environment = os.environ.copy()

    if url.host:
        environment["PGHOST"] = url.host

    if url.port:
        environment["PGPORT"] = str(url.port)

    if url.username:
        environment["PGUSER"] = url.username

    environment["PGDATABASE"] = database

    for option in ("sslmode", "sslcert", "sslkey", "sslrootcert"):
        if option in url.query:
            environment[f"PG{option.upper()}"] = str(url.query[option])

    return environment


def create_login_role(
    connection,
    role: str,
    password: str,
    *,
    createdb: bool = False,
) -> None:
    """Create a restricted LOGIN role with a safely quoted password."""
    password_literal = connection.execute(
        text("SELECT quote_literal(:password)"),
        {"password": password},
    ).scalar_one()

    database_attribute = "CREATEDB" if createdb else "NOCREATEDB"

    connection.exec_driver_sql(
        f"""
        CREATE ROLE {identifier(role)}
        WITH LOGIN
        {database_attribute}
        NOSUPERUSER
        NOCREATEROLE
        NOINHERIT
        NOREPLICATION
        CONNECTION LIMIT 5
        PASSWORD {password_literal}
        """
    )


def verify_role(role: str, *, expected_createdb: bool) -> None:
    """Verify the security attributes of one temporary role."""
    with admin_engine.connect() as connection:
        result = connection.execute(
            text(
                """
                SELECT
                    rolcanlogin,
                    rolsuper,
                    rolcreatedb,
                    rolcreaterole
                FROM pg_roles
                WHERE rolname = :role
                """
            ),
            {"role": role},
        ).mappings().one()

    check(result["rolcanlogin"], f"{role} cannot log in.")
    check(not result["rolsuper"], f"{role} is unexpectedly a superuser.")
    check(
        result["rolcreatedb"] == expected_createdb,
        f"{role} has unexpected CREATEDB privileges.",
    )
    check(
        not result["rolcreaterole"],
        f"{role} has unexpected CREATEROLE privileges.",
    )


def create_role_engine(
    role: str,
    database: str,
    *,
    isolation_level: str | None = None,
):
    """Create a fresh connection pool using one temporary LOGIN account."""
    role_url = admin_url.set(
        username=role,
        password=role_passwords[role],
        database=database,
    )

    options = {
        "poolclass": NullPool,
        "pool_pre_ping": True,
    }

    if isolation_level:
        options["isolation_level"] = isolation_level

    return create_engine(role_url, **options)


def terminate_and_drop_database(database: str) -> None:
    """Terminate test connections and drop a disposable database."""
    with admin_engine.connect() as connection:
        connection.execute(
            text(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = :database
                  AND pid <> pg_backend_pid()
                """
            ),
            {"database": database},
        )
        connection.exec_driver_sql(
            f"DROP DATABASE IF EXISTS {identifier(database)}"
        )


# ---------------------------------------------------------------------------
# Main verification
# ---------------------------------------------------------------------------

try:
    print("Checking administrative connection...")

    with admin_engine.connect() as connection:
        admin_identity = connection.execute(
            text(
                """
                SELECT
                    current_user AS role_name,
                    rolsuper
                FROM pg_roles
                WHERE rolname = current_user
                """
            )
        ).mappings().one()

    # The disposable test needs a superuser to create roles and clean up.
    # This is a guard on the test harness, not a production-role requirement.
    check(
        admin_identity["rolsuper"],
        "The DB_ADMIN_URL account must currently be a superuser "
        "to run this disposable role-verification script.",
    )
    print("Administrative connection verified.")

    # Create three short-lived LOGIN accounts.
    with admin_engine.begin() as connection:
        create_login_role(
            connection,
            admin_role,
            role_passwords[admin_role],
            createdb=True,
        )
        created_roles.append(admin_role)

        create_login_role(
            connection,
            migrator_role,
            role_passwords[migrator_role],
        )
        created_roles.append(migrator_role)

        create_login_role(
            connection,
            app_role,
            role_passwords[app_role],
        )
        created_roles.append(app_role)

    print("Three temporary LOGIN roles created.")

    # Permit the temporary admin role to connect to the maintenance DB
    # specified by DB_ADMIN_URL. The grant is revoked during cleanup.
    with admin_engine.connect() as connection:
        connection.exec_driver_sql(
            f"""
            GRANT CONNECT
            ON DATABASE {identifier(maintenance_database)}
            TO {identifier(admin_role)}
            """
        )
    maintenance_connect_granted = True

    verify_role(admin_role, expected_createdb=True)
    verify_role(migrator_role, expected_createdb=False)
    verify_role(app_role, expected_createdb=False)
    print("Role attributes verified.")

    # -----------------------------------------------------------------------
    # Test the independent admin LOGIN and its database/schema grants.
    # -----------------------------------------------------------------------

    admin_login_engine = create_role_engine(
        admin_role,
        maintenance_database,
        isolation_level="AUTOCOMMIT",
    )

    with admin_login_engine.connect() as connection:
        current_user = connection.execute(
            text("SELECT current_user")
        ).scalar_one()
        check(
            current_user == admin_role,
            "Admin login did not authenticate as the expected role.",
        )

        # CREATEDB should make the temporary admin the database owner.
        connection.exec_driver_sql(
            f"CREATE DATABASE {identifier(admin_probe_db)}"
        )
        admin_probe_created = True

        database_owner = connection.execute(
            text(
                """
                SELECT pg_get_userbyid(datdba)
                FROM pg_database
                WHERE datname = :database
                """
            ),
            {"database": admin_probe_db},
        ).scalar_one()
        check(
            database_owner == admin_role,
            "The temporary admin did not become owner of its new database.",
        )

        # As database owner, admin must be able to configure database ACLs.
        connection.exec_driver_sql(
            f"""
            REVOKE ALL PRIVILEGES
            ON DATABASE {identifier(admin_probe_db)}
            FROM PUBLIC
            """
        )
        connection.exec_driver_sql(
            f"""
            GRANT CONNECT
            ON DATABASE {identifier(admin_probe_db)}
            TO {identifier(migrator_role)}, {identifier(app_role)}
            """
        )

    # Connect to the admin-owned probe DB as the admin LOGIN and grant
    # schema privileges. On current PostgreSQL, public is owned by
    # pg_database_owner, which includes the database owner.
    admin_probe_engine = create_role_engine(admin_role, admin_probe_db)

    with admin_probe_engine.begin() as connection:
        connection.exec_driver_sql(
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC"
        )
        connection.exec_driver_sql(
            f"""
            GRANT USAGE, CREATE
            ON SCHEMA public
            TO {identifier(migrator_role)}
            """
        )
        connection.exec_driver_sql(
            f"""
            GRANT USAGE
            ON SCHEMA public
            TO {identifier(app_role)}
            """
        )

        for role in (migrator_role, app_role):
            can_connect = connection.execute(
                text(
                    """
                    SELECT has_database_privilege(
                        :role, :database, 'CONNECT'
                    )
                    """
                ),
                {"role": role, "database": admin_probe_db},
            ).scalar_one()
            check(
                can_connect,
                f"{role} cannot connect to the admin-created database.",
            )

        migration_can_create = connection.execute(
            text(
                """
                SELECT has_schema_privilege(
                    :role, 'public', 'CREATE'
                )
                """
            ),
            {"role": migrator_role},
        ).scalar_one()

        app_can_create = connection.execute(
            text(
                """
                SELECT has_schema_privilege(
                    :role, 'public', 'CREATE'
                )
                """
            ),
            {"role": app_role},
        ).scalar_one()

        check(
            migration_can_create,
            "Admin failed to grant schema CREATE to the migrator.",
        )
        check(
            not app_can_create,
            "App unexpectedly received schema CREATE permission.",
        )

    print(
        "Admin LOGIN, CREATEDB, database grants, and schema grants passed."
    )

    admin_probe_engine.dispose()
    admin_probe_engine = None

    # Drop the probe DB using the temporary admin LOGIN itself.
    with admin_login_engine.connect() as connection:
        connection.exec_driver_sql(
            f"DROP DATABASE {identifier(admin_probe_db)}"
        )
    admin_probe_created = False
    print("Admin permission-grant test and probe cleanup passed.")

    # -----------------------------------------------------------------------
    # Restore the saved backup into a different disposable database.
    # -----------------------------------------------------------------------

    with admin_engine.connect() as connection:
        connection.exec_driver_sql(
            f"CREATE DATABASE {identifier(temp_db)}"
        )
    created_database = True

    print(f"Temporary database created: {temp_db}")
    print("Restoring backup. Enter PostgreSQL password if prompted.")

    subprocess.run(
        [
            "pg_restore",
            "--exit-on-error",
            "--no-owner",
            "--no-acl",
            "--password",
            "--dbname",
            temp_db,
            str(BACKUP_FILE.resolve()),
        ],
        env=postgres_environment(admin_url, temp_db),
        check=True,
    )
    print("Backup restored.")

    # Superuser connection is used only to prepare this disposable copy.
    restore_engine = create_engine(
        admin_url.set(database=temp_db),
        poolclass=NullPool,
        pool_pre_ping=True,
    )

    tables = inspect(restore_engine).get_table_names(schema="public")
    check(
        "users" in tables and "alembic_version" in tables,
        "Expected application tables are missing from the restored backup.",
    )

    # -----------------------------------------------------------------------
    # Configure database/schema/table privileges on the disposable copy.
    # -----------------------------------------------------------------------

    print("Configuring temporary database permissions...")

    with restore_engine.begin() as connection:
        connection.exec_driver_sql(
            f"""
            REVOKE ALL PRIVILEGES
            ON DATABASE {identifier(temp_db)}
            FROM PUBLIC
            """
        )
        connection.exec_driver_sql(
            f"""
            GRANT CONNECT
            ON DATABASE {identifier(temp_db)}
            TO {identifier(migrator_role)}, {identifier(app_role)}
            """
        )
        connection.exec_driver_sql(
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC"
        )
        connection.exec_driver_sql(
            f"""
            GRANT USAGE, CREATE
            ON SCHEMA public
            TO {identifier(migrator_role)}
            """
        )
        connection.exec_driver_sql(
            f"""
            GRANT USAGE
            ON SCHEMA public
            TO {identifier(app_role)}
            """
        )

        # Migration role owns every existing public table, including the
        # Alembic version table. Indexes/constraints follow their table.
        for table in tables:
            connection.exec_driver_sql(
                f"""
                ALTER TABLE public.{identifier(table)}
                OWNER TO {identifier(migrator_role)}
                """
            )

        # Runtime API can read the migration version for readiness checks,
        # but it does not get DML privileges on alembic_version.
        connection.exec_driver_sql(
            f"""
            GRANT SELECT
            ON TABLE public.alembic_version
            TO {identifier(app_role)}
            """
        )

        for table in tables:
            if table == "alembic_version":
                continue
            connection.exec_driver_sql(
                f"""
                GRANT SELECT, INSERT, UPDATE, DELETE
                ON TABLE public.{identifier(table)}
                TO {identifier(app_role)}
                """
            )

    # -----------------------------------------------------------------------
    # Test migration permissions through the actual migration LOGIN.
    # -----------------------------------------------------------------------

    migration_engine = create_role_engine(migrator_role, temp_db)

    with migration_engine.connect() as connection:
        current_user = connection.execute(
            text("SELECT current_user")
        ).scalar_one()
        check(
            current_user == migrator_role,
            "Migration LOGIN did not authenticate as the expected role.",
        )

    print("Migration LOGIN connection passed.")

    # The migration LOGIN establishes default privileges for future tables
    # and sequences it creates in public.
    with migration_engine.begin() as connection:
        connection.exec_driver_sql(
            f"""
            ALTER DEFAULT PRIVILEGES IN SCHEMA public
            GRANT SELECT, INSERT, UPDATE, DELETE
            ON TABLES
            TO {identifier(app_role)}
            """
        )
        connection.exec_driver_sql(
            f"""
            ALTER DEFAULT PRIVILEGES IN SCHEMA public
            GRANT USAGE, SELECT
            ON SEQUENCES
            TO {identifier(app_role)}
            """
        )

    print("Default table and sequence privileges configured.")

    # Verify the migrator can alter an existing table and create a new one.
    probe_column = f"__migration_probe_{suffix}"
    probe_table = f"__login_probe_{suffix}"

    with migration_engine.begin() as connection:
        connection.exec_driver_sql(
            f"""
            ALTER TABLE public.users
            ADD COLUMN {identifier(probe_column)} INTEGER
            """
        )
        connection.exec_driver_sql(
            f"""
            CREATE TABLE public.{identifier(probe_table)} (
                id BIGSERIAL PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

    print("Migration ALTER TABLE and CREATE TABLE tests passed.")

    # -----------------------------------------------------------------------
    # Test application permissions through the actual app LOGIN.
    # -----------------------------------------------------------------------

    app_engine = create_role_engine(app_role, temp_db)

    with app_engine.connect() as connection:
        current_user = connection.execute(
            text("SELECT current_user")
        ).scalar_one()
        check(
            current_user == app_role,
            "Application LOGIN did not authenticate as the expected role.",
        )

        connection.execute(
            text("SELECT COUNT(*) FROM public.users")
        ).scalar_one()
        connection.execute(
            text("SELECT version_num FROM public.alembic_version")
        ).all()

    print("Application LOGIN and read tests passed.")

    with app_engine.connect() as connection:
        privileges = connection.execute(
            text(
                """
                SELECT
                    has_schema_privilege(
                        current_user, 'public', 'USAGE'
                    ) AS can_use_schema,
                    has_schema_privilege(
                        current_user, 'public', 'CREATE'
                    ) AS can_create_objects,
                    has_database_privilege(
                        current_user, current_database(), 'CONNECT'
                    ) AS can_connect,
                    has_database_privilege(
                        current_user, current_database(), 'CREATE'
                    ) AS can_create_schemas
                """
            )
        ).mappings().one()

    check(privileges["can_use_schema"], "App cannot use public schema.")
    check(
        not privileges["can_create_objects"],
        "App unexpectedly has schema CREATE permission.",
    )
    check(privileges["can_connect"], "App cannot connect to its database.")
    check(
        not privileges["can_create_schemas"],
        "App unexpectedly has database CREATE permission.",
    )

    # The app must only SELECT from Alembic's version table.
    with app_engine.connect() as connection:
        alembic_privileges = connection.execute(
            text(
                """
                SELECT
                    has_table_privilege(
                        current_user,
                        'public.alembic_version',
                        'SELECT'
                    ) AS can_select,
                    has_table_privilege(
                        current_user,
                        'public.alembic_version',
                        'INSERT'
                    ) AS can_insert,
                    has_table_privilege(
                        current_user,
                        'public.alembic_version',
                        'UPDATE'
                    ) AS can_update,
                    has_table_privilege(
                        current_user,
                        'public.alembic_version',
                        'DELETE'
                    ) AS can_delete
                """
            )
        ).mappings().one()

    check(
        alembic_privileges["can_select"]
        and not alembic_privileges["can_insert"]
        and not alembic_privileges["can_update"]
        and not alembic_privileges["can_delete"],
        "Alembic version table privileges are incorrect for the app role.",
    )

    # Verify app has DML privileges on each application table.
    with restore_engine.connect() as connection:
        for table in tables:
            if table == "alembic_version":
                continue
            dml = connection.execute(
                text(
                    """
                    SELECT
                        has_table_privilege(
                            :role, :relation, 'SELECT'
                        ) AS can_select,
                        has_table_privilege(
                            :role, :relation, 'INSERT'
                        ) AS can_insert,
                        has_table_privilege(
                            :role, :relation, 'UPDATE'
                        ) AS can_update,
                        has_table_privilege(
                            :role, :relation, 'DELETE'
                        ) AS can_delete
                    """
                ),
                {
                    "role": app_role,
                    "relation": f"public.{table}",
                },
            ).mappings().one()
            check(
                all(dml.values()),
                f"Application DML privileges are incomplete on {table}.",
            )

    print("Application DDL restrictions and table grants verified.")

    # Explicitly verify that the API LOGIN cannot create tables.
    app_ddl_denied = False
    try:
        with app_engine.begin() as connection:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.{identifier(f'__app_ddl_denied_{suffix}')} (
                    id INTEGER
                )
                """
            )
    except DBAPIError:
        app_ddl_denied = True

    check(
        app_ddl_denied,
        "Application role unexpectedly created a table.",
    )
    print("Application CREATE TABLE denial passed.")

    # Test INSERT, UPDATE, DELETE, and BIGSERIAL sequence access on the
    # future table created by the migrator after default privileges were set.
    with app_engine.begin() as connection:
        connection.execute(
            text(
                f"""
                INSERT INTO public.{identifier(probe_table)} (value)
                VALUES ('first')
                """
            )
        )
        connection.execute(
            text(
                f"""
                UPDATE public.{identifier(probe_table)}
                SET value = 'updated'
                WHERE value = 'first'
                """
            )
        )
        updated_value = connection.execute(
            text(
                f"""
                SELECT value
                FROM public.{identifier(probe_table)}
                WHERE value = 'updated'
                """
            )
        ).scalar_one()
        check(updated_value == "updated", "Application UPDATE test failed.")
        connection.execute(
            text(
                f"""
                DELETE FROM public.{identifier(probe_table)}
                WHERE value = 'updated'
                """
            )
        )

    print("Application INSERT, UPDATE, DELETE and sequence tests passed.")
    print("\nALL THREE LOGIN ROLE TESTS PASSED.")

finally:
    # -----------------------------------------------------------------------
    # Cleanup all temporary resources. Never drop roles if a test database
    # remains, because its ACLs/objects may still depend on those roles.
    # -----------------------------------------------------------------------

    for engine in (
        app_engine,
        migration_engine,
        restore_engine,
        admin_probe_engine,
        admin_login_engine,
    ):
        if engine is not None:
            engine.dispose()

    cleanup_successful = True

    if admin_probe_created:
        try:
            # The superuser admin connection can terminate and drop this DB
            # even if the temporary admin login failed during the test.
            terminate_and_drop_database(admin_probe_db)
            print(f"Admin probe database removed: {admin_probe_db}")
        except Exception as error:
            cleanup_successful = False
            print(f"WARNING: Admin probe cleanup failed: {error}")

    if created_database:
        try:
            terminate_and_drop_database(temp_db)
            print(f"Temporary database removed: {temp_db}")
        except Exception as error:
            cleanup_successful = False
            print(f"WARNING: Temporary database cleanup failed: {error}")

    if maintenance_connect_granted:
        try:
            with admin_engine.connect() as connection:
                connection.exec_driver_sql(
                    f"""
                    REVOKE CONNECT
                    ON DATABASE {identifier(maintenance_database)}
                    FROM {identifier(admin_role)}
                    """
                )
        except Exception as error:
            cleanup_successful = False
            print(f"WARNING: Maintenance grant cleanup failed: {error}")

    if created_roles and cleanup_successful:
        try:
            with admin_engine.begin() as connection:
                for role in reversed(created_roles):
                    connection.exec_driver_sql(
                        f"DROP ROLE IF EXISTS {identifier(role)}"
                    )
            print("Temporary login roles removed.")
        except Exception as error:
            cleanup_successful = False
            print(f"WARNING: Temporary role cleanup failed: {error}")

    admin_engine.dispose()

    if cleanup_successful:
        print("\nDISPOSABLE LOGIN ROLE TEST CLEANUP COMPLETED.")
    else:
        print(
            "\nWARNING: Cleanup was incomplete. Inspect PostgreSQL before rerunning."
        )
