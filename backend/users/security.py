
from argon2 import PasswordHasher
from argon2.exceptions import (
    VerifyMismatchError,
    VerificationError,
    InvalidHashError,
)


password_hasher = PasswordHasher()

# Precomputed Argon2 hash used to reduce login timing differences
# when an email address does not exist.
DUMMY_PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$"
    "MtfmFO04rg6QwZLZwx/iLA$"
    "c4QYTb+E1OyxY1CIBut3gvhIzyf9WH6yr1yde9Nu8GQ"
)


def hash_password(password: str) -> str:
    """Generate a secure Argon2 password hash."""
    return password_hasher.hash(password)


def verify_password(
    plain_password: str,
    hashed_password: str,
) -> bool:
    """Verify a password against its stored hash."""
    try:
        return password_hasher.verify(
            hashed_password,
            plain_password,
        )
    except (
        VerifyMismatchError,
        VerificationError,
        InvalidHashError,
    ):
        return False
