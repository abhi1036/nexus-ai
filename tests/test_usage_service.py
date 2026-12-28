import json
from uuid import uuid4

from sqlalchemy import select

from backend.users.models import User
from backend.usage.models import UsageEvent, UsageReservation
from backend.usage.service import (
    estimate_messages_tokens,
    get_admin_usage,
    get_user_usage,
    is_admin_email,
    record_usage,
    release_usage_reservation,
    reserve_user_usage,
)


def create_user(db_session):
    user = User(
        email=f"{uuid4()}@usage.example",
        password_hash="test-only-hash",
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


def test_token_estimator_handles_text_and_multimodal_messages():
    text_tokens = estimate_messages_tokens([
        {"role": "user", "content": "Explain database indexing."}
    ])
    image_tokens = estimate_messages_tokens([
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Describe this image."},
                {"type": "image_url", "image_url": {"url": "https://example.com/image.png"}},
            ],
        }
    ])

    assert text_tokens > 0
    assert image_tokens > text_tokens
    assert image_tokens >= 4096


def test_token_reservation_enforces_rolling_per_user_budget(db_session, monkeypatch):
    monkeypatch.setenv("USER_DAILY_TOKEN_LIMIT", "100")
    user = create_user(db_session)

    reservation, retry_after = reserve_user_usage(db_session, user.id, 80)
    assert reservation is not None
    assert retry_after == 0
    db_session.commit()

    blocked, retry_after = reserve_user_usage(db_session, user.id, 30)
    assert blocked is None
    assert retry_after > 0
    db_session.rollback()

    release_usage_reservation(db_session, reservation.id)
    db_session.commit()

    allowed, retry_after = reserve_user_usage(db_session, user.id, 30)
    assert allowed is not None
    assert retry_after == 0


def test_token_reservations_are_isolated_per_user(db_session, monkeypatch):
    monkeypatch.setenv("USER_DAILY_TOKEN_LIMIT", "100")
    user_one = create_user(db_session)
    user_two = create_user(db_session)

    first, _ = reserve_user_usage(db_session, user_one.id, 100)
    assert first is not None
    db_session.commit()

    second, retry_after = reserve_user_usage(db_session, user_two.id, 100)
    assert second is not None
    assert retry_after == 0


def test_usage_events_track_tokens_and_optional_cost(db_session, monkeypatch):
    user = create_user(db_session)
    monkeypatch.setenv(
        "MODEL_PRICING_JSON",
        json.dumps({
            "lightning": {
                "input_per_million": 0.10,
                "output_per_million": 0.20,
            }
        }),
    )

    event = record_usage(
        db_session,
        user_id=user.id,
        conversation_id=None,
        model_id="lightning",
        model_name="Nemotron Lightning",
        prompt_tokens=1000,
        completion_tokens=500,
    )
    db_session.flush()

    assert event.prompt_tokens == 1000
    assert event.completion_tokens == 500
    assert float(event.estimated_cost_usd) == 0.0002

    usage = get_user_usage(db_session, user.id)
    assert usage["daily"]["input_tokens"] == 1000
    assert usage["daily"]["output_tokens"] == 500
    assert usage["daily_used_tokens"] == 1500
    assert usage["daily_remaining_tokens"] < usage["daily_limit_tokens"]
    assert usage["cost_estimates_configured"] is True


def test_cost_is_not_fabricated_when_pricing_is_not_configured(db_session, monkeypatch):
    user = create_user(db_session)
    monkeypatch.delenv("MODEL_PRICING_JSON", raising=False)

    event = record_usage(
        db_session,
        user_id=user.id,
        conversation_id=None,
        model_id="lightning",
        model_name="Nemotron Lightning",
        prompt_tokens=100,
        completion_tokens=50,
    )

    assert event.estimated_cost_usd is None


def test_admin_email_allowlist_is_case_insensitive(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com, owner@example.com")

    assert is_admin_email("ADMIN@example.com") is True
    assert is_admin_email("other@example.com") is False


def test_admin_usage_includes_users_without_model_calls(db_session):
    first = create_user(db_session)
    second = create_user(db_session)
    record_usage(
        db_session,
        user_id=first.id,
        conversation_id=None,
        model_id="bolt",
        model_name="Nemotron Bolt",
        prompt_tokens=50,
        completion_tokens=20,
    )

    admin = get_admin_usage(db_session)

    assert admin["total_users"] >= 2
    first_row = next(item for item in admin["users"] if item["user_id"] == str(first.id))
    second_row = next(item for item in admin["users"] if item["user_id"] == str(second.id))
    assert first_row["requests_30d"] == 1
    assert first_row["input_tokens_30d"] == 50
    assert second_row["requests_30d"] == 0
