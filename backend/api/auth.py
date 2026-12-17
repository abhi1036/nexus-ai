
import logging
from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    status,
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database.connection import get_db
from backend.users.client_ip import get_client_ip
from backend.users.dependencies import get_current_user
from backend.users.email_service import send_verification_email
from backend.users.models import User
from backend.users.schemas import (
    UserRegister,
    UserLogin,
    UserResponse,
    TokenResponse,
    VerificationResponse,
    VerificationRequest,
)
from backend.users.security import (
    hash_password,
    verify_password,
    DUMMY_PASSWORD_HASH,
)
from backend.users.tokens import (
    create_access_token,
    decode_access_token_payload,
)
from backend.users.token_revocation_service import revoke_token
from backend.users.verification_service import (
    create_verification_token,
    verify_email_token,
)
from backend.users.rate_limit_service import can_resend_verification
from backend.users.ip_rate_limit_service import check_ip_rate_limit
from backend.users.login_rate_limit_service import (
    is_login_allowed,
    record_failed_login,
    clear_login_failures,
)


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])
bearer_scheme = HTTPBearer(auto_error=False)


def enforce_ip_rate_limit(
    request: Request,
    db: Session,
    endpoint: str,
):
    ip_address = get_client_ip(request)

    try:
        allowed, retry_after = check_ip_rate_limit(
            db,
            ip_address,
            endpoint,
        )

        if not allowed:
            db.rollback()

            logger.warning(
                "IP rate limit exceeded for endpoint %s",
                endpoint,
            )

            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

        db.commit()

    except HTTPException:
        raise

    except Exception:
        db.rollback()

        logger.exception(
            "IP rate-limit processing failed for endpoint %s",
            endpoint,
        )

        raise HTTPException(
            status_code=503,
            detail="Unable to process request. Please try again later.",
        )



@router.post(
    "/register",
    response_model=VerificationResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    request: UserRegister,
    http_request: Request,
    db: Session = Depends(get_db),
):
    enforce_ip_rate_limit(http_request, db, "register")

    email = str(request.email).strip().lower()

    try:
        existing_user = db.scalar(
            select(User).where(User.email == email)
        )

        if existing_user:
            raise HTTPException(
                status_code=409,
                detail="An account with this email already exists.",
            )

        user = User(
            email=email,
            password_hash=hash_password(request.password),
            is_verified=False,
        )

        db.add(user)
        db.flush()

        raw_token = create_verification_token(db, user)

        # Commit the account and verification token before email delivery.
        db.commit()

        logger.info(
            "User account created. User ID=%s",
            user.id,
        )

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError:
        db.rollback()

        logger.warning("Registration rejected due to duplicate account.")

        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists.",
        )

    except Exception:
        db.rollback()

        logger.exception("Unexpected registration failure.")

        raise HTTPException(
            status_code=503,
            detail="Unable to complete registration. Please try again later.",
        )

    # Email delivery is deliberately outside the database transaction.
    try:
        send_verification_email(email, raw_token)

    except Exception:
        logger.exception(
            "Account created but verification email delivery failed. "
            "User ID=%s",
            user.id,
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "Your account was created, but the verification email "
                "could not be sent. Please request a new verification email."
            ),
        )

    return VerificationResponse(
        message="Account created. Please check your email to verify it."
    )



@router.get(
    "/verify-email",
    response_model=VerificationResponse,
)
def verify_email(
    token: str,
    db: Session = Depends(get_db),
):
    try:
        verified = verify_email_token(db, token)

        if not verified:
            db.rollback()

            raise HTTPException(
                status_code=400,
                detail="Verification link is invalid or has expired.",
            )

        db.commit()

        logger.info("Email verification completed successfully.")

    except HTTPException:
        raise

    except Exception:
        db.rollback()

        logger.exception("Unexpected email verification failure.")

        raise HTTPException(
            status_code=500,
            detail="Unable to verify email. Please try again.",
        )

    return VerificationResponse(
        message="Email verified successfully. You can now log in."
    )


@router.post(
    "/resend-verification",
    response_model=VerificationResponse,
)
def resend_verification(
    request: VerificationRequest,
    http_request: Request,
    db: Session = Depends(get_db),
):
    enforce_ip_rate_limit(
        http_request,
        db,
        "resend-verification",
    )

    email = str(request.email).strip().lower()

    generic_response = VerificationResponse(
        message="If an eligible account exists, a verification email will be sent."
    )

    try:
        user = db.scalar(
            select(User).where(User.email == email)
        )

        if user is None or user.is_verified or not user.is_active:
            return generic_response

        if not can_resend_verification(db, user):
            db.rollback()
            return generic_response

        raw_token = create_verification_token(db, user)
        db.commit()

    except Exception:
        db.rollback()

        logger.exception("Verification resend request processing failed.")

        raise HTTPException(
            status_code=503,
            detail="Unable to process verification request. Please try again later.",
        )

    try:
        send_verification_email(user.email, raw_token)

        logger.info(
            "Verification email resend completed. User ID=%s",
            user.id,
        )

    except Exception:
        logger.exception(
            "Verification email delivery failed. User ID=%s",
            user.id,
        )

        raise HTTPException(
            status_code=503,
            detail="Unable to send verification email. Please try again later.",
        )

    return generic_response


@router.post(
    "/login",
    response_model=TokenResponse,
)
def login(
    request: UserLogin,
    http_request: Request,
    db: Session = Depends(get_db),
):
    email = str(request.email).strip().lower()

    enforce_ip_rate_limit(
        http_request,
        db,
        "login",
    )

    try:
        allowed, retry_after = is_login_allowed(db, email)

        if not allowed:
            db.rollback()

            logger.warning("Login rate limit exceeded.")

            raise HTTPException(
                status_code=429,
                detail="Too many login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

        user = db.scalar(
            select(User).where(User.email == email)
        )

        password_hash = (
            user.password_hash
            if user is not None
            else DUMMY_PASSWORD_HASH
        )

        password_valid = verify_password(
            request.password,
            password_hash,
        )

        if user is None or not password_valid:
            record_failed_login(db, email)
            db.commit()

            logger.warning("Login rejected due to invalid credentials.")

            raise HTTPException(
                status_code=401,
                detail="Invalid email or password.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        clear_login_failures(db, email)
        db.commit()

        if not user.is_active:
            raise HTTPException(
                status_code=403,
                detail="User account is inactive.",
            )

        if not user.is_verified:
            raise HTTPException(
                status_code=403,
                detail="Please verify your email before logging in.",
            )

        access_token = create_access_token(user.id)

        logger.info(
            "User login completed successfully. User ID=%s",
            user.id,
        )

        return TokenResponse(access_token=access_token)

    except HTTPException:
        raise

    except Exception:
        db.rollback()

        logger.exception("Unexpected login processing failure.")

        raise HTTPException(
            status_code=503,
            detail="Unable to process login. Please try again later.",
        )


@router.get(
    "/me",
    response_model=UserResponse,
)
def get_me(
    current_user: User = Depends(get_current_user),
):
    return current_user


@router.post("/logout")
def logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    try:
        payload = decode_access_token_payload(credentials.credentials)

        expires_at = datetime.fromtimestamp(
            payload["exp"],
            tz=timezone.utc,
        )

        revoke_token(
            db,
            payload["jti"],
            expires_at,
        )

        db.commit()

        logger.info(
            "User logout completed successfully. User ID=%s",
            current_user.id,
        )

    except Exception:
        db.rollback()

        logger.exception(
            "Logout processing failed. User ID=%s",
            current_user.id,
        )

        raise HTTPException(
            status_code=503,
            detail="Unable to complete logout. Please try again.",
        )

    return {
        "message": "Successfully logged out."
    }
