
from logging.config import fileConfig

from alembic import context

from backend.database.base import Base
from backend.database.migration_connection import (
    create_migration_engine,
    get_migration_database_url,
)

# Import all models so SQLAlchemy registers their tables.
from backend.sessions.models import Conversation, Message
from backend.users.models import User
from backend.users.verification_models import EmailVerificationToken
from backend.users.rate_limit_models import EmailVerificationAttempt
from backend.users.ip_rate_limit_models import IPRateLimitAttempt
from backend.users.login_rate_limit_models import LoginRateLimitAttempt
from backend.users.token_revocation_models import RevokedToken
from backend.users.chat_rate_limit_models import ChatRateLimitAttempt
from backend.usage.models import UsageEvent, UsageReservation


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without creating a database connection."""

    url = get_migration_database_url().render_as_string(
        hide_password=True
    )

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations using the dedicated migration engine."""

    migration_engine = create_migration_engine()

    try:
        with migration_engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )

            with context.begin_transaction():
                context.run_migrations()

    finally:
        migration_engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
