
import pytest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import Session, sessionmaker

from backend.database.base import Base
from backend.database.connection import engine, get_db
from backend.database.connection import engine, get_db, get_session_factory
from backend.main import app
# Prevent background workers from accessing the development database.
app.state.disable_background_workers = True

# Register all models with SQLAlchemy metadata.
from backend.sessions.models import Conversation, Message
from backend.users.models import User
from backend.users.verification_models import EmailVerificationToken
from backend.users.ip_rate_limit_models import IPRateLimitAttempt
from backend.users.login_rate_limit_models import LoginRateLimitAttempt
from backend.users.token_revocation_models import RevokedToken
from backend.users.chat_rate_limit_models import ChatRateLimitAttempt
from backend.usage.models import UsageEvent, UsageReservation

TEST_DATABASE_NAME = "nexus_ai_test"


@pytest.fixture(scope="session")
def test_engine():
    test_url = engine.url.set(database=TEST_DATABASE_NAME)

    if test_url.database != TEST_DATABASE_NAME:
        raise RuntimeError("Refusing to use a non-test database.")

    database_engine = create_engine(
        test_url,
        pool_pre_ping=True,
        poolclass=NullPool,
        echo=False
    )

    # Verify the actual connected database before modifying anything.
    with database_engine.connect() as connection:
        database_name = connection.execute(
            text("SELECT current_database()")
        ).scalar_one()

    if database_name != TEST_DATABASE_NAME:
        database_engine.dispose()
        raise RuntimeError(
            f"Expected {TEST_DATABASE_NAME}, connected to {database_name}"
        )

    # Reset only the dedicated test database.
    Base.metadata.drop_all(bind=database_engine)
    Base.metadata.create_all(bind=database_engine)

    yield database_engine

    Base.metadata.drop_all(bind=database_engine)
    database_engine.dispose()


@pytest.fixture
def db_session(test_engine):
    connection = test_engine.connect()
    transaction = connection.begin()

    session = Session(
        bind=connection,
        autoflush=False,
        autocommit=False,
        join_transaction_mode="create_savepoint"
    )

    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()



@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    def override_get_session_factory():
        return sessionmaker(
            bind=db_session.get_bind(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=True,
            join_transaction_mode="create_savepoint",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[
        get_session_factory
    ] = override_get_session_factory

    try:
        with TestClient(
            app,
            client=("127.0.0.1", 50000),
        ) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
