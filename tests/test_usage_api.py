import pytest

from backend.usage.service import record_usage
from tests.test_session_ownership import register_and_login


def test_user_usage_endpoint_is_authenticated_and_scoped_to_current_user(
    client,
    db_session,
    monkeypatch,
):
    user, headers = register_and_login(
        client,
        "usage-owner@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    other_user, other_headers = register_and_login(
        client,
        "usage-other@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    record_usage(
        db_session,
        user_id=__import__("uuid").UUID(user["id"]),
        conversation_id=None,
        model_id="lightning",
        model_name="Nemotron Lightning",
        prompt_tokens=1200,
        completion_tokens=300,
    )
    record_usage(
        db_session,
        user_id=__import__("uuid").UUID(other_user["id"]),
        conversation_id=None,
        model_id="bolt",
        model_name="Nemotron Bolt",
        prompt_tokens=9000,
        completion_tokens=1000,
    )
    db_session.commit()

    response = client.get("/api/usage/me", headers=headers)

    assert response.status_code == 200
    data = response.json()
    assert data["daily"]["input_tokens"] == 1200
    assert data["daily"]["output_tokens"] == 300
    assert data["daily_used_tokens"] == 1500
    assert [item["model_id"] for item in data["by_model"]] == ["lightning"]

    unauthenticated = client.get("/api/usage/me")
    assert unauthenticated.status_code == 401


def test_admin_usage_endpoint_requires_allowlisted_email(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "usage-admin@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    forbidden = client.get("/api/usage/admin", headers=headers)
    assert forbidden.status_code == 403

    monkeypatch.setenv("ADMIN_EMAILS", "usage-admin@example.com")
    allowed = client.get("/api/usage/admin", headers=headers)

    assert allowed.status_code == 200
    data = allowed.json()
    assert data["total_users"] >= 1
    assert any(user["email"] == "usage-admin@example.com" for user in data["users"])


def test_non_admin_cannot_read_platform_usage(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "usage-member@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    monkeypatch.setenv("ADMIN_EMAILS", "usage-admin@example.com")

    response = client.get("/api/usage/admin", headers=headers)
    assert response.status_code == 403
