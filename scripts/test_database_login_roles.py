
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool


# --------------------------------------------------
# Configuration
# --------------------------------------------------

values = dotenv_values(".env")


def get_setting(name):
    return os.environ.get(name) or values.get(name)


database_url_raw = get_setting("DATABASE_URL")
admin_url_raw = get_setting("DB_ADMIN_URL")

if not database_url_raw or not admin_url_raw:
    raise SystemExit(
        "DATABASE_URL or DB_ADMIN_URL is missing."
    )

database_url = make_url(database_url_raw)
admin_url = make_url(admin_url_raw)

if not database_url.database:
    raise SystemExit("DATABASE_URL has no database name.")

if not shutil.which("pg_restore"):
    raise SystemExit("pg_restore was not found in PATH.")

backup_file = Path(
    r"backups\nexus_ai_20261217_234826.dump"
)

if not backup_file.is_file():
    raise SystemExit(f"Backup not found: {backup_file}")

maintenance_database = admin_url.database or "postgres"

suffix = uuid4().hex[:8]

temp_db = f"nexus_ai_login_test_{suffix}"
admin_probe_db = f"nexus_ai_admin_probe_{suffix}"

admin_role = f"nexus_ai_admin_test_{suffix}"
migrator_role = f"nexus_ai_migrator_test_{suffix}"
app_role = f"nexus_ai_app_test_{suffix}"

# Random credentials exist only in memory.
passwords = {
    admin_role: secrets.token_urlsafe(36),
    migrator_role: secrets.token_urlsafe(36),
    app_role: secrets.token_urlsafe(36),
}

created_roles = []
created_database = False
admin_probe_created = False
maintenance_connect_granted = False

admin_engine = create_engine(
    admin_url,
    isolation_level="AUTOCOMMIT",
    poolclass=NullPool,
    pool_pre_ping=True,
)

quote = admin_engine.dialect.identifier_preparer.quote

restore_engine = None
admin_login_engine = None
admin_probe_engine = None
migration_engine = None
app_engine = None


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def postgres_environment(url, database):
    env = os.environ.copy()

    if url.host:
        env["PGHOST"] = url.host

    if url.port:
        env["PGPORT"] = str(url.port)

    if url.username:
        env["PGUSER"] = url.username

    env["PGDATABASE"] = database

    for option in (
        "sslmode",
        "sslcert",
        "sslkey",
        "sslrootcert",
    ):
        if option in url.query:
            env[f"PG{option.upper()}"] = str(url.query[option])

    return env


def create_login_role(connection, role, password, createdb=False):
    password_literal = connection.execute(
        text("SELECT quote_literal(:password)"),
        {"password": password},
    ).scalar_one()

    database_attribute = "CREATEDB" if createdb else "NOCREATEDB"

    connection.exec_driver_sql(
        f"""
        CREATE ROLE {quote(role)}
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


def verify_role(role, expected_createdb):
    with admin_engine.connect() as connection:
        result = connection.execute(
            text("""
                SELECT
                    rolcanlogin,
                    rolsuper,
                    rolcreatedb,
                    rolcreaterole
                FROM pg_roles
                WHERE rolname = :role
            """),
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


def create_role_engine(role, database, isolation_level=None):
    url = admin_url.set(
        username=role,
        password=passwords[role],
        database=database,
    )

    options = {
        "poolclass": NullPool,
        "pool_pre_ping": True,
    }

    if isolation_level:
        options["isolation_level"] = isolation_level

    return create_engine(url, **options)


# --------------------------------------------------
# Main test
# --------------------------------------------------

try:
    print("Checking administrative connection...")

    with admin_engine.connect() as connection:
        identity = connection.execute(
            text("""
                SELECT rolsuper
                FROM pg_roles
                WHERE rolname = current_user
            """)
        ).scalar_one()

        check(
            identity,
            "The current administrative account must be a superuser "
            "for this disposable role test.",
        )

    print("Administrative connection verified.")

    # Create the three temporary LOGIN roles.
    with admin_engine.begin() as connection:
        create_login_role(
            connection,
            admin_role,
            passwords[admin_role],
            createdb=True,
        )
        created_roles.append(admin_role)

        create_login_role(
            connection,
            migrator_role,
            passwords[migrator_role],
        )
        created_roles.append(migrator_role)

        create_login_role(
            connection,
            app_role,
            passwords[app_role],
        )
        created_roles.append(app_role)

    print("Three temporary LOGIN roles created.")

    # Temporarily grant the admin test role access to the
    # maintenance database used by DB_ADMIN_URL.
    with admin_engine.connect() as connection:
        connection.exec_driver_sql(
            f"""
            GRANT CONNECT
            ON DATABASE {quote(maintenance_database)}
            TO {quote(admin_role)}
            """
        )

    maintenance_connect_granted = True

    # Verify independent role configuration.
    verify_role(admin_role, expected_createdb=True)
    verify_role(migrator_role, expected_createdb=False)
    verify_role(app_role, expected_createdb=False)

    print("Role attributes verified.")


    # --------------------------------------------------
    # Test independent admin LOGIN and permission grants
    # --------------------------------------------------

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
            "Admin login did not authenticate as expected.",
        )

        connection.exec_driver_sql(
            f"CREATE DATABASE {quote(admin_probe_db)}"
        )

        admin_probe_created = True

        # The database owner grants access to the other roles.
        connection.exec_driver_sql(
            f"""
            REVOKE ALL PRIVILEGES
            ON DATABASE {quote(admin_probe_db)}
            FROM PUBLIC
            """
        )

        connection.exec_driver_sql(
            f"""
            GRANT CONNECT
            ON DATABASE {quote(admin_probe_db)}
            TO {quote(migrator_role)}, {quote(app_role)}
            """
        )

    # Connect to the newly created database as its owner.
    admin_probe_engine = create_role_engine(
        admin_role,
        admin_probe_db,
    )

    try:
        with admin_probe_engine.begin() as connection:

            connection.exec_driver_sql(
                "REVOKE CREATE ON SCHEMA public FROM PUBLIC"
            )

            connection.exec_driver_sql(
                f"""
                GRANT USAGE, CREATE
                ON SCHEMA public
                TO {quote(migrator_role)}
                """
            )

            connection.exec_driver_sql(
                f"""
                GRANT USAGE
                ON SCHEMA public
                TO {quote(app_role)}
                """
            )

            for role in (migrator_role, app_role):
                can_connect = connection.execute(
                    text("""
                        SELECT has_database_privilege(
                            :role, :database, 'CONNECT'
                        )
                    """),
                    {
                        "role": role,
                        "database": admin_probe_db,
                    },
                ).scalar_one()

                check(
                    can_connect,
                    f"{role} cannot connect to admin-created database.",
                )

            migration_can_create = connection.execute(
                text("""
                    SELECT has_schema_privilege(
                        :role, 'public', 'CREATE'
                    )
                """),
                {"role": migrator_role},
            ).scalar_one()

            app_can_create = connection.execute(
                text("""
                    SELECT has_schema_privilege(
                        :role, 'public', 'CREATE'
                    )
                """),
                {"role": app_role},
            ).scalar_one()

            check(
                migration_can_create,
                "Admin failed to grant schema CREATE to migrator.",
            )

            check(
                not app_can_create,
                "App unexpectedly received schema CREATE permission.",
            )

        # Verify both grantees can authenticate independently to the
        # database created and configured by the non-superuser admin.
        admin_probe_migrator_engine = create_role_engine(
            migrator_role,
            admin_probe_db,
        )
        admin_probe_app_engine = create_role_engine(
            app_role,
            admin_probe_db,
        )

        try:
            with admin_probe_migrator_engine.connect() as connection:
                actual_user = connection.execute(
                    text("SELECT current_user")
                ).scalar_one()
                check(
                    actual_user == migrator_role,
                    "Migrator could not log in to the admin-created database.",
                )
                can_create = connection.execute(
                    text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
                ).scalar_one()
                check(can_create, "Migrator lacks CREATE on public schema.")

            with admin_probe_app_engine.connect() as connection:
                actual_user = connection.execute(
                    text("SELECT current_user")
                ).scalar_one()
                check(
                    actual_user == app_role,
                    "App could not log in to the admin-created database.",
                )
                can_create = connection.execute(
                    text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
                ).scalar_one()
                check(
                    not can_create,
                    "App unexpectedly has CREATE on public schema.",
                )
        finally:
            admin_probe_migrator_engine.dispose()
            admin_probe_app_engine.dispose()

        print(
            "Admin LOGIN, CREATEDB, database grants, schema grants, "
            "and grantee login tests passed."
        )

    finally:
        admin_probe_engine.dispose()

    # Remove the probe database.
    with admin_login_engine.connect() as connection:
        connection.exec_driver_sql(
            f"DROP DATABASE {quote(admin_probe_db)}"
        )

        admin_probe_created = False

    print("Admin permission-grant test cleanup passed.")

    # --------------------------------------------------
    # Create disposable database and restore backup
    # --------------------------------------------------

    with admin_engine.connect() as connection:
        connection.exec_driver_sql(
            f"CREATE DATABASE {quote(temp_db)}"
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
            str(backup_file.resolve()),
        ],
        env=postgres_environment(admin_url, temp_db),
        check=True,
    )

    print("Backup restored.")

    # Connect as the administrative superuser to configure
    # the permissions on the disposable database.
    restore_engine = create_engine(
        admin_url.set(database=temp_db),
        poolclass=NullPool,
        pool_pre_ping=True,
    )

    tables = inspect(restore_engine).get_table_names(
        schema="public"
    )

    check(
        "users" in tables and "alembic_version" in tables,
        "Expected application tables are missing.",
    )

    # --------------------------------------------------
    # Apply permissions
    # --------------------------------------------------

    print("Configuring temporary database permissions...")

    with restore_engine.begin() as connection:

        connection.exec_driver_sql(
            f"""
            REVOKE ALL PRIVILEGES
            ON DATABASE {quote(temp_db)}
            FROM PUBLIC
            """
        )

        connection.exec_driver_sql(
            f"""
            GRANT CONNECT
            ON DATABASE {quote(temp_db)}
            TO {quote(migrator_role)}, {quote(app_role)}
            """
        )

        connection.exec_driver_sql(
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC"
        )

        connection.exec_driver_sql(
            f"""
            GRANT USAGE, CREATE
            ON SCHEMA public
            TO {quote(migrator_role)}
            """
        )

        connection.exec_driver_sql(
            f"""
            GRANT USAGE
            ON SCHEMA public
            TO {quote(app_role)}
            """
        )

        # Transfer existing table ownership to the migration role.
        for table in tables:
            connection.exec_driver_sql(
                f"""
                ALTER TABLE public.{quote(table)}
                OWNER TO {quote(migrator_role)}
                """
            )

        # The application needs read access to Alembic's version table
        # for the readiness endpoint.
        connection.exec_driver_sql(
            f"""
            GRANT SELECT
            ON TABLE public.alembic_version
            TO {quote(app_role)}
            """
        )

        # Application data tables receive DML privileges.
        for table in tables:
            if table == "alembic_version":
                continue

            connection.exec_driver_sql(
                f"""
                GRANT SELECT, INSERT, UPDATE, DELETE
                ON TABLE public.{quote(table)}
                TO {quote(app_role)}
                """
            )

    # --------------------------------------------------
    # Test the actual migration LOGIN
    # --------------------------------------------------

    migration_engine = create_role_engine(
        migrator_role,
        temp_db,
    )

    with migration_engine.connect() as connection:
        actual_user = connection.execute(
            text("SELECT current_user")
        ).scalar_one()

        check(
            actual_user == migrator_role,
            "Migration LOGIN did not authenticate correctly.",
        )

    print("Migration LOGIN connection passed.")

    # Configure default privileges while authenticated as migrator.
    with migration_engine.begin() as connection:
        connection.exec_driver_sql(
            f"""
            ALTER DEFAULT PRIVILEGES IN SCHEMA public
            GRANT SELECT, INSERT, UPDATE, DELETE
            ON TABLES
            TO {quote(app_role)}
            """
        )

        connection.exec_driver_sql(
            f"""
            ALTER DEFAULT PRIVILEGES IN SCHEMA public
            GRANT USAGE, SELECT
            ON SEQUENCES
            TO {quote(app_role)}
            """
        )

    print("Default table and sequence privileges configured.")

    # Verify migration role can alter an existing table and create
    # a new table using its own LOGIN.
    probe_column = f"__migration_probe_{suffix}"
    probe_table = f"__login_probe_{suffix}"

    with migration_engine.begin() as connection:
        connection.exec_driver_sql(
            f"""
            ALTER TABLE public.users
            ADD COLUMN {quote(probe_column)} INTEGER
            """
        )

        connection.exec_driver_sql(
            f"""
            CREATE TABLE public.{quote(probe_table)} (
                id BIGSERIAL PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

    print("Migration ALTER TABLE and CREATE TABLE tests passed.")

    # --------------------------------------------------
    # Test the actual application LOGIN
    # --------------------------------------------------

    app_engine = create_role_engine(
        app_role,
        temp_db,
    )

    with app_engine.connect() as connection:
        actual_user = connection.execute(
            text("SELECT current_user")
        ).scalar_one()

        check(
            actual_user == app_role,
            "Application LOGIN did not authenticate correctly.",
        )

        connection.execute(
            text("SELECT COUNT(*) FROM public.users")
        ).scalar_one()

        connection.execute(
            text("SELECT version_num FROM public.alembic_version")
        ).all()

    print("Application LOGIN and read tests passed.")

    # Check database and schema restrictions.
    with app_engine.connect() as connection:
        privileges = connection.execute(
            text("""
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
            """)
        ).mappings().one()

    check(privileges["can_use_schema"], "App cannot use public schema.")
    check(not privileges["can_create_objects"], "App can create schema objects.")
    check(privileges["can_connect"], "App cannot connect to its database.")
    check(not privileges["can_create_schemas"], "App can create schemas.")

    # Application must not be able to modify Alembic's version table.
    with app_engine.connect() as connection:
        can_update_alembic = connection.execute(
            text("""
                SELECT has_table_privilege(
                    current_user,
                    'public.alembic_version',
                    'UPDATE'
                )
            """)
        ).scalar_one()

    check(
        not can_update_alembic,
        "App unexpectedly has UPDATE access to alembic_version.",
    )

    print("Application DDL restrictions verified.")

    # Test that the app cannot create a table.
    app_ddl_denied = False

    try:
        with app_engine.begin() as connection:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.__app_ddl_denied_{suffix} (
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

    # Test actual INSERT, UPDATE, DELETE using the application LOGIN.
    # The test table includes BIGSERIAL so sequence permissions
    # are tested as well.
    with app_engine.begin() as connection:
        connection.execute(
            text(
                f"""
                INSERT INTO public.{probe_table} (value)
                VALUES ('first')
                """
            )
        )

        connection.execute(
            text(
                f"""
                UPDATE public.{probe_table}
                SET value = 'updated'
                WHERE value = 'first'
                """
            )
        )

        updated_value = connection.execute(
            text(
                f"""
                SELECT value
                FROM public.{probe_table}
                WHERE value = 'updated'
                """
            )
        ).scalar_one()

        check(
            updated_value == "updated",
            "Application UPDATE test failed.",
        )

        connection.execute(
            text(
                f"""
                DELETE FROM public.{probe_table}
                WHERE value = 'updated'
                """
            )
        )

    print("Application INSERT, UPDATE, DELETE and sequence tests passed.")

    # Verify application has no DML permission on Alembic version table.
    with restore_engine.connect() as connection:
        alembic_privileges = connection.execute(
            text("""
                SELECT
                    has_table_privilege(
                        :role, 'public.alembic_version', 'SELECT'
                    ) AS can_select,
                    has_table_privilege(
                        :role, 'public.alembic_version', 'UPDATE'
                    ) AS can_update
            """),
            {"role": app_role},
        ).mappings().one()

    check(
        alembic_privileges["can_select"]
        and not alembic_privileges["can_update"],
        "Alembic version table privileges are incorrect.",
    )

    print("\nALL THREE LOGIN ROLE TESTS PASSED.")

finally:
    # --------------------------------------------------
    # Cleanup
    # --------------------------------------------------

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

    # Remove any temporary database that the admin role created.
    if admin_probe_created:
        try:
            with admin_engine.connect() as connection:
                connection.exec_driver_sql(
                    f"DROP DATABASE IF EXISTS {quote(admin_probe_db)}"
                )
        except Exception as error:
            cleanup_successful = False
            print(f"WARNING: Admin probe cleanup failed: {error}")

    # Remove restored test database.
    if created_database:
        try:
            with admin_engine.connect() as connection:
                connection.execute(
                    text("""
                        SELECT pg_terminate_backend(pid)
                        FROM pg_stat_activity
                        WHERE datname = :database
                          AND pid <> pg_backend_pid()
                    """),
                    {"database": temp_db},
                )

                connection.exec_driver_sql(
                    f"DROP DATABASE IF EXISTS {quote(temp_db)}"
                )

            print(f"Temporary database removed: {temp_db}")

        except Exception as error:
            cleanup_successful = False
            print(f"WARNING: Database cleanup failed: {error}")

    # Revoke the temporary maintenance-database grant.
    if maintenance_connect_granted:
        try:
            with admin_engine.connect() as connection:
                connection.exec_driver_sql(
                    f"""
                    REVOKE CONNECT
                    ON DATABASE {quote(maintenance_database)}
                    FROM {quote(admin_role)}
                    """
                )
        except Exception as error:
            cleanup_successful = False
            print(f"WARNING: Maintenance grant cleanup failed: {error}")

    # Remove temporary test roles only after database cleanup.
    if created_roles and cleanup_successful:
        try:
            with admin_engine.begin() as connection:
                for role in reversed(created_roles):
                    connection.exec_driver_sql(
                        f"DROP ROLE IF EXISTS {quote(role)}"
                    )

            print("Temporary login roles removed.")

        except Exception as error:
            print(f"WARNING: Role cleanup failed: {error}")

    admin_engine.dispose()

    if cleanup_successful:
        print("\nDISPOSABLE LOGIN ROLE TEST CLEANUP COMPLETED.")
    else:
        print(
            "\nWARNING: Cleanup was incomplete. "
            "Inspect PostgreSQL before rerunning."
        )
