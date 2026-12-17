import json

from sqlalchemy import select

from backend.api import auth as auth_api
from backend.sessions.models import Conversation, Message
from backend.users.models import User
from tests.test_session_ownership import register_and_login, create_session


def test_full_registration_verification_login_journey(
    client, db_session, monkeypatch
):
    delivered = []

    def fake_send_email(email, token):
        delivered.append({"email": email, "token": token})

    monkeypatch.setattr(auth_api, "send_verification_email", fake_send_email)

    registration = client.post(
        "/api/auth/register",
        json={
            "email": "journey@example.com",
            "password": "SecurePass123",
        },
    )
    assert registration.status_code == 201
    assert len(delivered) == 1

    user = db_session.scalar(
        select(User).where(User.email == "journey@example.com")
    )
    assert user is not None
    assert user.is_verified is False

    pre_verification_login = client.post(
        "/api/auth/login",
        json={
            "email": "journey@example.com",
            "password": "SecurePass123",
        },
    )
    assert pre_verification_login.status_code == 403

    verification = client.get(
        "/api/auth/verify-email",
        params={"token": delivered[0]["token"]},
    )
    assert verification.status_code == 200

    login = client.post(
        "/api/auth/login",
        json={
            "email": "journey@example.com",
            "password": "SecurePass123",
        },
    )
    assert login.status_code == 200
    access_token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "journey@example.com"
    assert me.json()["is_verified"] is True


def test_authenticated_session_chat_and_history_journey(
    client, db_session, monkeypatch
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "full-chat-journey@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    created = client.post(
        "/api/sessions/",
        headers=headers,
        json={"title": "End-to-end chat journey"},
    )
    assert created.status_code == 201
    session_id = created.json()["id"]

    def fake_executor(**kwargs):
        yield {"type": "content", "content": "Nexus integration response."}
        yield {
            "type": "metrics",
            "model_id": "lightning",
            "model_name": "Nemotron 3.5 Lightning",
            "prompt_tokens": 9,
            "completion_tokens": 4,
            "first_token_latency": 0.1,
            "total_time": 0.3,
        }

    monkeypatch.setattr(chat_api, "execute_with_fallback", fake_executor)

    chat = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": session_id,
            "messages": [
                {"role": "user", "content": "Run the integration journey."}
            ],
        },
    )
    assert chat.status_code == 200
    assert "Nexus integration response." in chat.text
    assert "data: [DONE]" in chat.text

    detail = client.get(f"/api/sessions/{session_id}", headers=headers)
    assert detail.status_code == 200
    messages = detail.json()["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Run the integration journey."
    assert messages[1]["content"] == "Nexus integration response."
    assert messages[1]["model_id"] == "lightning"

    stored_conversation = db_session.scalar(
        select(Conversation).where(Conversation.id == session_id)
    )
    assert stored_conversation is not None
    assert stored_conversation.title == "End-to-end chat journey"


def test_logout_invalidates_token_for_protected_endpoints(
    client, db_session, monkeypatch
):
    _, headers = register_and_login(
        client,
        "logout-journey@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    before_logout = client.get("/api/auth/me", headers=headers)
    assert before_logout.status_code == 200

    logout = client.post("/api/auth/logout", headers=headers)
    assert logout.status_code == 200

    after_logout = client.get("/api/auth/me", headers=headers)
    assert after_logout.status_code == 401

    sessions_after_logout = client.get("/api/sessions/", headers=headers)
    assert sessions_after_logout.status_code == 401


def test_user_cannot_retrieve_another_users_session_in_full_journey(
    client, db_session, monkeypatch
):
    _, owner_headers = register_and_login(
        client,
        "journey-owner@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    _, other_headers = register_and_login(
        client,
        "journey-other@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    private_session = create_session(
        client, owner_headers, "Private integration conversation"
    )

    owner_detail = client.get(
        f"/api/sessions/{private_session['id']}",
        headers=owner_headers,
    )
    assert owner_detail.status_code == 200

    other_detail = client.get(
        f"/api/sessions/{private_session['id']}",
        headers=other_headers,
    )
    assert other_detail.status_code == 404

    other_list = client.get("/api/sessions/", headers=other_headers)
    assert other_list.status_code == 200
    assert all(
        item["id"] != private_session["id"]
        for item in other_list.json()
    )
