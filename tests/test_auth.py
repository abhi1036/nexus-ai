
import pytest

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.api import auth
from backend.users.models import User
from backend.users.security import hash_password, verify_password
from backend.users.verification import hash_verification_token
from backend.users.verification_models import EmailVerificationToken
from backend.users.rate_limit_models import EmailVerificationAttempt
from backend.users.ip_rate_limit_models import IPRateLimitAttempt
from backend.users.login_rate_limit_models import LoginRateLimitAttempt
from backend.users.login_rate_limit_service import count_login_failures, hash_email
from backend.users.token_revocation_models import RevokedToken
from backend.users.tokens import decode_access_token_payload


@pytest.fixture
def mock_email_delivery(monkeypatch):
    sent_emails = []

    def fake_send_email(recipient_email, verification_token):
        sent_emails.append({
            "email": recipient_email,
            "token": verification_token,
        })
        return "test-email-id"

    monkeypatch.setattr(
        auth,
        "send_verification_email",
        fake_send_email
    )

    return sent_emails


def create_verified_user(
    db_session,
    email="login@example.com",
    password="SecurePass123"
):
    user = User(
        email=email,
        password_hash=hash_password(password),
        is_active=True,
        is_verified=True,
    )

    db_session.add(user)
    db_session.flush()

    return user


def create_unverified_user(
    db_session,
    email="resend@example.com",
    password="SecurePass123"
):
    user = User(
        email=email,
        password_hash=hash_password(password),
        is_active=True,
        is_verified=False,
    )

    db_session.add(user)
    db_session.flush()

    return user


def get_attempts(db_session, user_id):
    return db_session.scalars(
        select(EmailVerificationAttempt).where(
            EmailVerificationAttempt.user_id == user_id
        )
    ).all()


def test_register_user_success(client, db_session, mock_email_delivery):
    response = client.post(
        "/api/auth/register",
        json={
            "email": "alice@example.com",
            "password": "SecurePass123"
        }
    )

    assert response.status_code == 201
    assert response.json()["message"] == (
        "Account created. Please check your email to verify it."
    )

    user = db_session.scalar(
        select(User).where(User.email == "alice@example.com")
    )

    assert user is not None
    assert user.is_verified is False
    assert len(mock_email_delivery) == 1
    assert mock_email_delivery[0]["email"] == "alice@example.com"

    stored_token = db_session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )

    assert stored_token is not None
    assert stored_token.token_hash == hash_verification_token(
        mock_email_delivery[0]["token"]
    )


def test_register_duplicate_email(client, mock_email_delivery):
    payload = {
        "email": "duplicate@example.com",
        "password": "SecurePass123"
    }

    first_response = client.post("/api/auth/register", json=payload)
    second_response = client.post("/api/auth/register", json=payload)

    assert first_response.status_code == 201
    assert second_response.status_code == 409
    assert len(mock_email_delivery) == 1


def test_password_is_stored_as_argon2_hash(
    client,
    db_session,
    mock_email_delivery
):
    password = "SecurePass123"
    email = "hashcheck@example.com"

    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": password}
    )

    assert response.status_code == 201

    user = db_session.scalar(
        select(User).where(User.email == email)
    )

    assert user is not None
    assert user.password_hash != password
    assert user.password_hash.startswith("$argon2")
    assert verify_password(password, user.password_hash)


def test_register_rejects_short_password(client, mock_email_delivery):
    response = client.post(
        "/api/auth/register",
        json={
            "email": "shortpass@example.com",
            "password": "123"
        }
    )

    assert response.status_code == 422
    assert mock_email_delivery == []


def test_login_success(client, db_session):
    create_verified_user(db_session)

    response = client.post(
        "/api/auth/login",
        json={
            "email": "login@example.com",
            "password": "SecurePass123"
        }
    )

    assert response.status_code == 200

    data = response.json()

    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert len(data["access_token"]) > 0


def test_login_rejects_unverified_user(client, db_session):
    user = create_verified_user(db_session)
    user.is_verified = False

    response = client.post(
        "/api/auth/login",
        json={
            "email": user.email,
            "password": "SecurePass123"
        }
    )

    assert response.status_code == 403
    assert response.json()["detail"] == (
        "Please verify your email before logging in."
    )


def test_login_with_wrong_password(client, db_session):
    create_verified_user(db_session)

    response = client.post(
        "/api/auth/login",
        json={
            "email": "login@example.com",
            "password": "WrongPassword123"
        }
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password."


def test_login_with_unknown_email(client):
    response = client.post(
        "/api/auth/login",
        json={
            "email": "unknown@example.com",
            "password": "SecurePass123"
        }
    )

    assert response.status_code == 401


def test_login_rejects_inactive_user(client, db_session):
    user = create_verified_user(db_session)
    user.is_active = False

    response = client.post(
        "/api/auth/login",
        json={
            "email": user.email,
            "password": "SecurePass123"
        }
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "User account is inactive."


def test_auth_me_without_token(client):
    response = client.get("/api/auth/me")
    assert response.status_code == 401


def test_auth_me_with_invalid_token(client):
    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer invalid.test.token"}
    )

    assert response.status_code == 401


def test_auth_me_returns_authenticated_user(client, db_session):
    user = create_verified_user(db_session)

    login_response = client.post(
        "/api/auth/login",
        json={
            "email": user.email,
            "password": "SecurePass123"
        }
    )

    assert login_response.status_code == 200

    token = login_response.json()["access_token"]

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)
    assert response.json()["email"] == user.email
    assert response.json()["is_verified"] is True


def test_verify_email_endpoint(client, db_session, mock_email_delivery):
    registration = client.post(
        "/api/auth/register",
        json={
            "email": "verify-endpoint@example.com",
            "password": "SecurePass123"
        }
    )

    assert registration.status_code == 201

    token = mock_email_delivery[0]["token"]

    response = client.get(
        "/api/auth/verify-email",
        params={"token": token}
    )

    assert response.status_code == 200

    user = db_session.scalar(
        select(User).where(
            User.email == "verify-endpoint@example.com"
        )
    )

    assert user.is_verified is True


def test_verify_email_rejects_invalid_token(client):
    response = client.get(
        "/api/auth/verify-email",
        params={"token": "invalid-token"}
    )

    assert response.status_code == 400


def test_resend_verification(client, db_session, mock_email_delivery):
    user = create_unverified_user(db_session)

    response = client.post(
        "/api/auth/resend-verification",
        json={"email": user.email}
    )

    assert response.status_code == 200
    assert len(mock_email_delivery) == 1
    assert mock_email_delivery[0]["email"] == user.email

    attempts = get_attempts(db_session, user.id)
    assert len(attempts) == 1

    token_record = db_session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )

    assert token_record is not None
    assert token_record.token_hash == hash_verification_token(
        mock_email_delivery[0]["token"]
    )


def test_resend_verification_unknown_email(client, mock_email_delivery):
    response = client.post(
        "/api/auth/resend-verification",
        json={"email": "unknown@example.com"}
    )

    assert response.status_code == 200
    assert len(mock_email_delivery) == 0


def test_resend_verification_cooldown(
    client,
    db_session,
    mock_email_delivery
):
    user = create_unverified_user(
        db_session,
        "cooldown-api@example.com"
    )

    payload = {"email": user.email}

    first_response = client.post(
        "/api/auth/resend-verification",
        json=payload
    )

    second_response = client.post(
        "/api/auth/resend-verification",
        json=payload
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    assert first_response.json() == second_response.json()
    assert len(mock_email_delivery) == 1
    assert len(get_attempts(db_session, user.id)) == 1


def test_resend_verification_maximum_attempts(
    client,
    db_session,
    mock_email_delivery
):
    user = create_unverified_user(
        db_session,
        "maximum-api@example.com"
    )

    payload = {"email": user.email}

    for attempt_number in range(5):
        response = client.post(
            "/api/auth/resend-verification",
            json=payload
        )

        assert response.status_code == 200

        attempts = get_attempts(db_session, user.id)
        latest_attempt = max(
            attempts,
            key=lambda attempt: attempt.attempted_at
        )

        # Simulate the 60-second cooldown having elapsed.
        latest_attempt.attempted_at = (
            datetime.now(timezone.utc)
            - timedelta(seconds=61)
        )

        db_session.flush()

    sixth_response = client.post(
        "/api/auth/resend-verification",
        json=payload
    )

    assert sixth_response.status_code == 200
    assert len(mock_email_delivery) == 5
    assert len(get_attempts(db_session, user.id)) == 5


def test_resend_verification_delivery_failure(
    client,
    db_session,
    monkeypatch
):
    user = create_unverified_user(
        db_session,
        "delivery-failure@example.com"
    )

    def failing_email_delivery(recipient_email, verification_token):
        raise RuntimeError("Simulated email provider failure")

    monkeypatch.setattr(
        auth,
        "send_verification_email",
        failing_email_delivery
    )

    response = client.post(
        "/api/auth/resend-verification",
        json={"email": user.email}
    )

    assert response.status_code == 503

    # The attempt must remain recorded despite email failure.
    attempts = get_attempts(db_session, user.id)
    assert len(attempts) == 1

    # The newly generated token is committed as well.
    token_record = db_session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )

    assert token_record is not None

def test_registration_ip_limit_returns_429(
    client,
    mock_email_delivery,
):
    # Five registrations from the same client IP are allowed.
    for number in range(5):
        response = client.post(
            "/api/auth/register",
            json={
                "email": f"ip-limit-{number}@example.com",
                "password": "SecurePass123",
            },
        )
        assert response.status_code == 201

    # Sixth registration is blocked.
    response = client.post(
        "/api/auth/register",
        json={
            "email": "ip-limit-sixth@example.com",
            "password": "SecurePass123",
        },
    )

    assert response.status_code == 429
    assert response.json()["detail"] == (
        "Too many requests. Please try again later."
    )
    assert int(response.headers["Retry-After"]) > 0

    assert len(mock_email_delivery) == 5


def test_resend_ip_limit_returns_429(client):
    # Unknown emails still count toward the IP limit.
    for number in range(10):
        response = client.post(
            "/api/auth/resend-verification",
            json={"email": f"unknown-{number}@example.com"},
        )
        assert response.status_code == 200

    response = client.post(
        "/api/auth/resend-verification",
        json={"email": "another-unknown@example.com"},
    )

    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0


def test_changing_email_does_not_bypass_registration_ip_limit(
    client,
    mock_email_delivery,
):
    for number in range(5):
        response = client.post(
            "/api/auth/register",
            json={
                "email": f"changing-email-{number}@example.com",
                "password": "SecurePass123",
            },
        )
        assert response.status_code == 201

    response = client.post(
        "/api/auth/register",
        json={
            "email": "completely-different@example.com",
            "password": "SecurePass123",
        },
    )

    assert response.status_code == 429
    assert len(mock_email_delivery) == 5


def test_forwarded_for_header_cannot_bypass_ip_limit(
    client,
    mock_email_delivery,
):
    for number in range(5):
        response = client.post(
            "/api/auth/register",
            headers={
                "X-Forwarded-For": f"198.51.100.{number + 1}",
            },
            json={
                "email": f"spoof-test-{number}@example.com",
                "password": "SecurePass123",
            },
        )

        assert response.status_code == 201

    # A different forwarded address must not bypass the actual client IP limit.
    response = client.post(
        "/api/auth/register",
        headers={
            "X-Forwarded-For": "203.0.113.200",
        },
        json={
            "email": "spoof-test-sixth@example.com",
            "password": "SecurePass123",
        },
    )

    assert response.status_code == 429
    assert len(mock_email_delivery) == 5


def test_ip_limits_are_independent_between_endpoints(
    client,
    mock_email_delivery,
):
    # Exhaust registration limit.
    for number in range(5):
        response = client.post(
            "/api/auth/register",
            json={
                "email": f"independent-{number}@example.com",
                "password": "SecurePass123",
            },
        )
        assert response.status_code == 201

    # Registration is blocked.
    blocked_response = client.post(
        "/api/auth/register",
        json={
            "email": "independent-sixth@example.com",
            "password": "SecurePass123",
        },
    )
    assert blocked_response.status_code == 429

    # Resend has its own independent IP limit.
    resend_response = client.post(
        "/api/auth/resend-verification",
        json={"email": "unknown-independent@example.com"},
    )

    assert resend_response.status_code == 200


def test_login_blocks_after_five_failed_attempts(client, db_session):
    create_verified_user(db_session)

    for attempt in range(5):
        response = client.post(
            "/api/auth/login",
            json={
                "email": "login@example.com",
                "password": "WrongPassword123",
            },
        )
        assert response.status_code == 401, f"Attempt {attempt + 1} failed"

    response = client.post(
        "/api/auth/login",
        json={
            "email": "login@example.com",
            "password": "SecurePass123",
        },
    )

    assert response.status_code == 429
    assert "Retry-After" in response.headers
    assert response.json()["detail"] == (
        "Too many login attempts. Please try again later."
    )


def test_login_rate_limits_unknown_email(client, db_session):
    for attempt in range(5):
        response = client.post(
            "/api/auth/login",
            json={
                "email": "unknown@example.com",
                "password": "SomePassword123",
            },
        )
        assert response.status_code == 401

    response = client.post(
        "/api/auth/login",
        json={
            "email": "unknown@example.com",
            "password": "SomePassword123",
        },
    )

    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_successful_login_clears_failed_attempts(client, db_session):
    user = create_verified_user(db_session)

    for _ in range(3):
        response = client.post(
            "/api/auth/login",
            json={
                "email": user.email,
                "password": "WrongPassword123",
            },
        )
        assert response.status_code == 401

    assert count_login_failures(db_session, user.email) == 3

    response = client.post(
        "/api/auth/login",
        json={
            "email": user.email,
            "password": "SecurePass123",
        },
    )

    assert response.status_code == 200
    assert count_login_failures(db_session, user.email) == 0


def test_login_ip_limit_blocks_excessive_requests(client):
    for attempt in range(20):
        response = client.post(
            "/api/auth/login",
            json={
                "email": f"unknown{attempt}@example.com",
                "password": "SomePassword123",
            },
        )
        assert response.status_code == 401

    response = client.post(
        "/api/auth/login",
        json={
            "email": "unknown-final@example.com",
            "password": "SomePassword123",
        },
    )

    assert response.status_code == 429
    assert "Retry-After" in response.headers



def test_logout_revokes_access_token(client, db_session):
    user = create_verified_user(db_session)

    login_response = client.post(
        "/api/auth/login",
        json={
            "email": user.email,
            "password": "SecurePass123",
        },
    )

    assert login_response.status_code == 200
    access_token = login_response.json()["access_token"]

    payload = decode_access_token_payload(access_token)
    token_id = payload["jti"]

    logout_response = client.post(
        "/api/auth/logout",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    assert logout_response.status_code == 200
    assert logout_response.json()["message"] == "Successfully logged out."

    revoked_token = db_session.query(RevokedToken).filter_by(
        jti=token_id
    ).first()

    assert revoked_token is not None

    # The same token must no longer access protected endpoints.
    me_response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    assert me_response.status_code == 401


def test_logout_rejects_already_revoked_token(client, db_session):
    user = create_verified_user(db_session)

    login_response = client.post(
        "/api/auth/login",
        json={
            "email": user.email,
            "password": "SecurePass123",
        },
    )

    access_token = login_response.json()["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    first_logout = client.post(
        "/api/auth/logout",
        headers=headers,
    )

    assert first_logout.status_code == 200

    second_logout = client.post(
        "/api/auth/logout",
        headers=headers,
    )

    assert second_logout.status_code == 401


def test_logout_requires_authentication(client):
    response = client.post("/api/auth/logout")

    assert response.status_code == 401
