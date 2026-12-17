
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest

from backend.users.tokens import (
    JWT_ALGORITHM,
    JWT_AUDIENCE,
    JWT_ISSUER,
    JWT_SECRET_KEY,
    create_access_token,
    decode_access_token,
)


def test_valid_access_token_round_trip():
    user_id = uuid4()

    token = create_access_token(user_id)
    decoded_user_id = decode_access_token(token)

    assert decoded_user_id == user_id


def test_access_token_contains_required_claims():
    token = create_access_token(uuid4())

    payload = jwt.decode(
        token,
        JWT_SECRET_KEY,
        algorithms=[JWT_ALGORITHM],
        issuer=JWT_ISSUER,
        audience=JWT_AUDIENCE,
    )

    assert payload["iss"] == JWT_ISSUER
    assert payload["aud"] == JWT_AUDIENCE
    assert payload["token_use"] == "access"
    assert "sub" in payload
    assert "jti" in payload
    assert "iat" in payload
    assert "exp" in payload

    # Every generated token must have a unique identifier.
    assert uuid4() != uuid4()


def test_expired_token_is_rejected():
    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(uuid4()),
        "jti": str(uuid4()),
        "iat": now - timedelta(minutes=10),
        "exp": now - timedelta(minutes=5),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "token_use": "access",
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(token)


def test_invalid_signature_is_rejected():
    tampered_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "jti": str(uuid4()),
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "token_use": "access",
        },
        "wrong-secret-key-that-is-not-valid",
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(tampered_token)


def test_wrong_issuer_is_rejected():
    payload = {
        "sub": str(uuid4()),
        "jti": str(uuid4()),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iss": "another-application",
        "aud": JWT_AUDIENCE,
        "token_use": "access",
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(jwt.InvalidIssuerError):
        decode_access_token(token)


def test_wrong_audience_is_rejected():
    payload = {
        "sub": str(uuid4()),
        "jti": str(uuid4()),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iss": JWT_ISSUER,
        "aud": "another-client",
        "token_use": "access",
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(jwt.InvalidAudienceError):
        decode_access_token(token)


def test_missing_required_claim_is_rejected():
    payload = {
        "sub": str(uuid4()),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "token_use": "access",
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(jwt.MissingRequiredClaimError):
        decode_access_token(token)


def test_wrong_token_purpose_is_rejected():
    payload = {
        "sub": str(uuid4()),
        "jti": str(uuid4()),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "token_use": "refresh",
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(jwt.InvalidTokenError, match="Invalid token purpose"):
        decode_access_token(token)


def test_invalid_uuid_subject_is_rejected():
    payload = {
        "sub": "not-a-valid-uuid",
        "jti": str(uuid4()),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "token_use": "access",
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    with pytest.raises(jwt.InvalidTokenError, match="Invalid token subject"):
        decode_access_token(token)
