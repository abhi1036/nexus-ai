
import os
import uuid

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import jwt
from backend.core.environment import load_app_environment


PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_app_environment(PROJECT_ROOT / ".env")

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
JWT_ACCESS_TOKEN_EXPIRE_MINUTES = int(
    os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "30")
)

JWT_ISSUER = "nexus-ai"
JWT_AUDIENCE = "nexus-ai-client"


if not JWT_SECRET_KEY:
    raise RuntimeError("JWT_SECRET_KEY is missing from .env")

if JWT_ALGORITHM != "HS256":
    raise RuntimeError(
        "Unsupported JWT algorithm. Only HS256 is currently allowed."
    )

if len(JWT_SECRET_KEY.encode("utf-8")) < 32:
    raise RuntimeError(
        "JWT_SECRET_KEY must contain at least 32 bytes."
    )

if JWT_ACCESS_TOKEN_EXPIRE_MINUTES <= 0:
    raise RuntimeError(
        "JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be positive."
    )


def create_access_token(user_id: UUID) -> str:
    """Create a signed JWT access token with a unique token ID."""

    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(
            minutes=JWT_ACCESS_TOKEN_EXPIRE_MINUTES
        ),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "token_use": "access",
    }

    return jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )


def decode_access_token_payload(token: str) -> dict:
    """Verify a JWT and return its complete validated payload."""

    payload = jwt.decode(
        token,
        JWT_SECRET_KEY,
        algorithms=[JWT_ALGORITHM],
        issuer=JWT_ISSUER,
        audience=JWT_AUDIENCE,
        options={
            "require": [
                "sub",
                "jti",
                "iat",
                "exp",
                "iss",
                "aud",
                "token_use",
            ]
        },
    )

    if payload.get("token_use") != "access":
        raise jwt.InvalidTokenError(
            "Invalid token purpose."
        )

    try:
        UUID(payload["sub"])
    except (ValueError, TypeError, KeyError) as exc:
        raise jwt.InvalidTokenError("Invalid token subject.") from exc

    try:
        UUID(payload["jti"])
    except (ValueError, TypeError, KeyError) as exc:
        raise jwt.InvalidTokenError("Invalid token ID.") from exc

    if not isinstance(payload["exp"], (int, float)):
        raise jwt.InvalidTokenError("Invalid token expiration.")

    return payload


def decode_access_token(token: str) -> UUID:
    """Verify a JWT and return its user UUID."""

    payload = decode_access_token_payload(token)
    return UUID(payload["sub"])
