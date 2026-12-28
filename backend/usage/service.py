import json
import logging
import math
import os

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from backend.users.models import User
from backend.usage.models import UsageEvent, UsageReservation

logger = logging.getLogger(__name__)

DEFAULT_DAILY_TOKEN_LIMIT = 500_000
RESERVATION_TTL = timedelta(hours=2)


def estimate_text_tokens(value: str) -> int:
    """Conservative tokenizer-independent estimate; provider usage remains authoritative."""

    if not value:
        return 0
    encoded_length = len(value.encode("utf-8"))
    return max(1, math.ceil(encoded_length / 3))


def _estimate_content_tokens(content) -> int:
    if isinstance(content, str):
        return estimate_text_tokens(content)
    if isinstance(content, list):
        total = 0
        for item in content:
            if not isinstance(item, dict):
                total += estimate_text_tokens(str(item))
                continue
            item_type = item.get("type")
            if item_type in {"image", "image_url"}:
                # Image tokenization is provider/model dependent. Reserve a safe floor.
                total += 4096
            elif item_type in {"video", "audio"}:
                total += 8192
            elif isinstance(item.get("text"), str):
                total += estimate_text_tokens(item["text"])
            else:
                total += estimate_text_tokens(json.dumps(item, ensure_ascii=False))
        return total
    if isinstance(content, dict):
        if content.get("type") in {"image", "image_url"}:
            return 4096
        return estimate_text_tokens(json.dumps(content, ensure_ascii=False))
    return estimate_text_tokens(str(content))


def estimate_messages_tokens(messages: list[dict]) -> int:
    """Estimate prompt tokens including a per-message framing allowance."""

    total = 0
    for message in messages:
        total += 8
        total += estimate_text_tokens(str(message.get("role", "")))
        total += _estimate_content_tokens(message.get("content", ""))
    return total + 4


def get_daily_token_limit() -> int:
    raw = os.getenv("USER_DAILY_TOKEN_LIMIT", str(DEFAULT_DAILY_TOKEN_LIMIT))
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError("USER_DAILY_TOKEN_LIMIT must be an integer.") from exc
    if value < 1:
        raise RuntimeError("USER_DAILY_TOKEN_LIMIT must be greater than zero.")
    return value


def _advisory_lock_key(user_id: UUID) -> int:
    digest = sha256(f"usage:{user_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


def reserve_user_usage(
    db: Session,
    user_id: UUID,
    reserved_tokens: int,
    *,
    now: datetime | None = None,
) -> tuple[UsageReservation | None, int]:
    """Atomically reserve a user's estimated rolling-24-hour token budget."""

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    reserved_tokens = max(1, int(reserved_tokens))
    cutoff = now - timedelta(hours=24)
    limit = get_daily_token_limit()

    db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": _advisory_lock_key(user_id)},
    )
    db.execute(
        delete(UsageReservation).where(UsageReservation.expires_at <= now)
    )

    consumed = db.scalar(
        select(func.coalesce(
            func.sum(UsageEvent.prompt_tokens + UsageEvent.completion_tokens), 0
        )).where(
            UsageEvent.user_id == user_id,
            UsageEvent.created_at >= cutoff,
        )
    ) or 0

    reserved = db.scalar(
        select(func.coalesce(func.sum(UsageReservation.reserved_tokens), 0)).where(
            UsageReservation.user_id == user_id,
            UsageReservation.expires_at > now,
        )
    ) or 0

    if int(consumed) + int(reserved) + reserved_tokens > limit:
        oldest_event = db.scalar(
            select(func.min(UsageEvent.created_at)).where(
                UsageEvent.user_id == user_id,
                UsageEvent.created_at >= cutoff,
            )
        )
        earliest_reservation_expiry = db.scalar(
            select(func.min(UsageReservation.expires_at)).where(
                UsageReservation.user_id == user_id,
                UsageReservation.expires_at > now,
            )
        )
        candidate_expiries = []
        if oldest_event is not None:
            candidate_expiries.append(oldest_event + timedelta(hours=24))
        if earliest_reservation_expiry is not None:
            candidate_expiries.append(earliest_reservation_expiry)
        retry_at = min(candidate_expiries) if candidate_expiries else now + timedelta(minutes=1)
        return None, max(1, int((retry_at - now).total_seconds()))

    reservation = UsageReservation(
        user_id=user_id,
        reserved_tokens=reserved_tokens,
        created_at=now,
        expires_at=now + RESERVATION_TTL,
    )
    db.add(reservation)
    db.flush()
    return reservation, 0


def release_usage_reservation(db: Session, reservation_id: UUID | None) -> None:
    if reservation_id is None:
        return
    db.execute(
        delete(UsageReservation).where(UsageReservation.id == reservation_id)
    )


def resize_usage_reservation(
    db: Session,
    reservation_id: UUID | None,
    reserved_tokens: int,
) -> None:
    """Resize an active reservation after internal summary calls have completed."""

    if reservation_id is None:
        return
    reservation = db.get(UsageReservation, reservation_id)
    if reservation is not None:
        reservation.reserved_tokens = max(0, int(reserved_tokens))
        db.flush()


def _get_model_rates() -> dict:
    """Optional rates in USD per million tokens, keyed by internal model ID."""

    raw = os.getenv("MODEL_PRICING_JSON", "").strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("MODEL_PRICING_JSON is invalid; cost estimates are disabled.")
        return {}
    return value if isinstance(value, dict) else {}


def record_usage(
    db: Session,
    *,
    user_id: UUID,
    conversation_id: UUID | None,
    model_id: str,
    model_name: str,
    prompt_tokens: int,
    completion_tokens: int,
    usage_type: str = "chat",
) -> UsageEvent:
    prompt_tokens = max(0, int(prompt_tokens or 0))
    completion_tokens = max(0, int(completion_tokens or 0))
    rates = _get_model_rates().get(model_id)
    cost = None

    if isinstance(rates, dict):
        try:
            input_rate = float(rates["input_per_million"])
            output_rate = float(rates["output_per_million"])
            if input_rate >= 0 and output_rate >= 0:
                cost = (
                    prompt_tokens * input_rate
                    + completion_tokens * output_rate
                ) / 1_000_000
        except (KeyError, TypeError, ValueError):
            logger.warning("Invalid pricing configuration for model %s.", model_id)

    event = UsageEvent(
        user_id=user_id,
        conversation_id=conversation_id,
        model_id=model_id,
        model_name=model_name,
        usage_type=usage_type,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        estimated_cost_usd=cost,
    )
    db.add(event)
    db.flush()
    return event


def get_user_usage(db: Session, user_id: UUID, *, now=None) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day_start = now - timedelta(hours=24)
    month_start = now - timedelta(days=30)
    limit = get_daily_token_limit()

    def aggregate(start):
        row = db.execute(
            select(
                func.count(UsageEvent.id),
                func.coalesce(func.sum(UsageEvent.prompt_tokens), 0),
                func.coalesce(func.sum(UsageEvent.completion_tokens), 0),
                func.sum(UsageEvent.estimated_cost_usd),
            ).where(
                UsageEvent.user_id == user_id,
                UsageEvent.created_at >= start,
            )
        ).one()
        return {
            "requests": int(row[0] or 0),
            "input_tokens": int(row[1] or 0),
            "output_tokens": int(row[2] or 0),
            "estimated_cost_usd": float(row[3]) if row[3] is not None else None,
        }

    daily = aggregate(day_start)
    monthly = aggregate(month_start)
    by_model_rows = db.execute(
        select(
            UsageEvent.model_id,
            UsageEvent.model_name,
            func.count(UsageEvent.id),
            func.coalesce(func.sum(UsageEvent.prompt_tokens), 0),
            func.coalesce(func.sum(UsageEvent.completion_tokens), 0),
            func.sum(UsageEvent.estimated_cost_usd),
        ).where(
            UsageEvent.user_id == user_id,
            UsageEvent.created_at >= month_start,
        ).group_by(UsageEvent.model_id, UsageEvent.model_name)
    ).all()

    used_daily = daily["input_tokens"] + daily["output_tokens"]
    return {
        "daily_limit_tokens": limit,
        "daily_used_tokens": used_daily,
        "daily_remaining_tokens": max(0, limit - used_daily),
        "daily_usage_percent": min(100, round(used_daily * 100 / limit, 1)),
        "daily": daily,
        "last_30_days": monthly,
        "by_model": [
            {
                "model_id": row[0],
                "model_name": row[1],
                "requests": int(row[2] or 0),
                "input_tokens": int(row[3] or 0),
                "output_tokens": int(row[4] or 0),
                "estimated_cost_usd": float(row[5]) if row[5] is not None else None,
            }
            for row in by_model_rows
        ],
        "cost_estimates_configured": bool(_get_model_rates()),
        "period": "rolling 24 hours and rolling 30 days",
    }


def get_admin_usage(db: Session, *, now=None) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(days=30)
    rows = db.execute(
        select(
            User.id,
            User.email,
            User.created_at,
            func.count(UsageEvent.id),
            func.coalesce(func.sum(UsageEvent.prompt_tokens), 0),
            func.coalesce(func.sum(UsageEvent.completion_tokens), 0),
            func.sum(UsageEvent.estimated_cost_usd),
        )
        .outerjoin(
            UsageEvent,
            (UsageEvent.user_id == User.id) & (UsageEvent.created_at >= cutoff),
        )
        .group_by(User.id, User.email, User.created_at)
        .order_by(User.created_at.desc())
    ).all()

    users = []
    for row in rows:
        users.append({
            "user_id": str(row[0]),
            "email": row[1],
            "created_at": row[2].isoformat() if row[2] else None,
            "requests_30d": int(row[3] or 0),
            "input_tokens_30d": int(row[4] or 0),
            "output_tokens_30d": int(row[5] or 0),
            "estimated_cost_usd_30d": float(row[6]) if row[6] is not None else None,
        })

    return {
        "total_users": len(users),
        "active_users_30d": sum(1 for user in users if user["requests_30d"] > 0),
        "users": users,
        "cost_estimates_configured": bool(_get_model_rates()),
    }


def is_admin_email(email: str) -> bool:
    configured = {
        item.strip().casefold()
        for item in os.getenv("ADMIN_EMAILS", "").split(",")
        if item.strip()
    }
    return bool(email and email.casefold() in configured)
