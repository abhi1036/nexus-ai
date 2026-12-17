
from sqlalchemy import select

from backend.api import auth
from backend.sessions.models import Conversation
from backend.users.models import User
from backend.users.verification import hash_verification_token
from backend.users.verification_models import EmailVerificationToken


def register_and_login(
    client,
    email,
    password="SecurePass123",
    db_session=None,
    monkeypatch=None
):
    sent_emails = []

    def fake_send_email(recipient_email, verification_token):
        sent_emails.append({
            "email": recipient_email,
            "token": verification_token
        })
        return "test-email-id"

    assert db_session is not None
    assert monkeypatch is not None

    monkeypatch.setattr(
        auth,
        "send_verification_email",
        fake_send_email
    )

    register_response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password
        }
    )

    assert register_response.status_code == 201
    assert len(sent_emails) == 1

    raw_token = sent_emails[0]["token"]

    stored_token = db_session.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.token_hash
            == hash_verification_token(raw_token)
        )
    )

    assert stored_token is not None

    verification_response = client.get(
        "/api/auth/verify-email",
        params={"token": raw_token}
    )

    assert verification_response.status_code == 200

    user = db_session.scalar(
        select(User).where(User.email == email)
    )

    assert user is not None
    assert user.is_verified is True

    login_response = client.post(
        "/api/auth/login",
        json={
            "email": email,
            "password": password
        }
    )

    assert login_response.status_code == 200

    token = login_response.json()["access_token"]

    return {
        "id": str(user.id),
        "email": user.email
    }, {
        "Authorization": f"Bearer {token}"
    }


def create_session(client, headers, title):
    response = client.post(
        "/api/sessions/",
        headers=headers,
        json={"title": title}
    )

    assert response.status_code == 201
    return response.json()


def test_session_creation_assigns_authenticated_owner(
    client,
    db_session,
    monkeypatch
):
    user, headers = register_and_login(
        client,
        "owner@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    session = create_session(
        client,
        headers,
        "My Private Conversation"
    )

    conversation = db_session.scalar(
        select(Conversation).where(
            Conversation.id == session["id"]
        )
    )

    assert conversation is not None
    assert str(conversation.user_id) == user["id"]


def test_users_only_see_their_own_sessions(
    client,
    db_session,
    monkeypatch
):
    _, headers_a = register_and_login(
        client,
        "usera@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    _, headers_b = register_and_login(
        client,
        "userb@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    session_a = create_session(
        client,
        headers_a,
        "Account A Conversation"
    )

    session_b = create_session(
        client,
        headers_b,
        "Account B Conversation"
    )

    response_a = client.get(
        "/api/sessions/",
        headers=headers_a
    )

    response_b = client.get(
        "/api/sessions/",
        headers=headers_b
    )

    assert response_a.status_code == 200
    assert response_b.status_code == 200

    ids_a = {item["id"] for item in response_a.json()}
    ids_b = {item["id"] for item in response_b.json()}

    assert session_a["id"] in ids_a
    assert session_b["id"] not in ids_a

    assert session_b["id"] in ids_b
    assert session_a["id"] not in ids_b


def test_cross_user_get_session_returns_404(
    client,
    db_session,
    monkeypatch
):
    _, headers_a = register_and_login(
        client,
        "getowner@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    _, headers_b = register_and_login(
        client,
        "getattacker@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    session = create_session(
        client,
        headers_a,
        "Private Conversation"
    )

    response = client.get(
        f"/api/sessions/{session['id']}",
        headers=headers_b
    )

    assert response.status_code == 404


def test_cross_user_update_session_returns_404(
    client,
    db_session,
    monkeypatch
):
    _, headers_a = register_and_login(
        client,
        "patchowner@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    _, headers_b = register_and_login(
        client,
        "patchattacker@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    session = create_session(
        client,
        headers_a,
        "Original Title"
    )

    response = client.patch(
        f"/api/sessions/{session['id']}",
        headers=headers_b,
        json={"title": "Hacked Title"}
    )

    assert response.status_code == 404

    owner_response = client.get(
        f"/api/sessions/{session['id']}",
        headers=headers_a
    )

    assert owner_response.status_code == 200
    assert owner_response.json()["title"] == "Original Title"


def test_cross_user_delete_session_returns_404(
    client,
    db_session,
    monkeypatch
):
    _, headers_a = register_and_login(
        client,
        "deleteowner@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    _, headers_b = register_and_login(
        client,
        "deleteattacker@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    session = create_session(
        client,
        headers_a,
        "Protected Conversation"
    )

    response = client.delete(
        f"/api/sessions/{session['id']}",
        headers=headers_b
    )

    assert response.status_code == 404

    owner_response = client.get(
        f"/api/sessions/{session['id']}",
        headers=headers_a
    )

    assert owner_response.status_code == 200


def test_session_endpoint_requires_authentication(client):
    response = client.get("/api/sessions/")

    assert response.status_code == 401

def test_archive_restore_and_archived_session_filter(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "archive-test@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    session = create_session(
        client,
        headers,
        "Archive Lifecycle Test",
    )

    session_id = session["id"]

    # Archive the conversation.
    archive_response = client.patch(
        f"/api/sessions/{session_id}",
        headers=headers,
        json={"is_archived": True},
    )

    assert archive_response.status_code == 200
    assert archive_response.json()["is_archived"] is True

    # Archived conversations are hidden by default.
    default_list = client.get(
        "/api/sessions/",
        headers=headers,
    )

    assert default_list.status_code == 200
    assert session_id not in {
        item["id"] for item in default_list.json()
    }

    # They appear when explicitly requested.
    archived_list = client.get(
        "/api/sessions/",
        headers=headers,
        params={"include_archived": True},
    )

    assert archived_list.status_code == 200
    assert session_id in {
        item["id"] for item in archived_list.json()
    }

    # Restore the conversation.
    restore_response = client.patch(
        f"/api/sessions/{session_id}",
        headers=headers,
        json={"is_archived": False},
    )

    assert restore_response.status_code == 200
    assert restore_response.json()["is_archived"] is False

    restored_list = client.get(
        "/api/sessions/",
        headers=headers,
    )

    assert session_id in {
        item["id"] for item in restored_list.json()
    }


def test_session_search_matches_title_and_message_content(
    client,
    db_session,
    monkeypatch,
):
    from uuid import UUID

    from backend.sessions.models import Message

    _, headers = register_and_login(
        client,
        "search-test@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    session = create_session(
        client,
        headers,
        "Quarterly Planning Notes",
    )

    session_id = session["id"]

    db_session.add(
        Message(
            conversation_id=UUID(session_id),
            role="user",
            content="Unique integration testing phrase",
        )
    )

    db_session.flush()

    # Search by conversation title.
    title_response = client.get(
        "/api/sessions/",
        headers=headers,
        params={"search": "Quarterly Planning"},
    )

    assert title_response.status_code == 200
    assert session_id in {
        item["id"] for item in title_response.json()
    }

    # Search by message content.
    content_response = client.get(
        "/api/sessions/",
        headers=headers,
        params={"search": "Unique integration testing phrase"},
    )

    assert content_response.status_code == 200
    assert session_id in {
        item["id"] for item in content_response.json()
    }


def test_session_detail_returns_message_history(
    client,
    db_session,
    monkeypatch,
):
    from uuid import UUID

    from backend.sessions.models import Message

    _, headers = register_and_login(
        client,
        "history-test@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    session = create_session(
        client,
        headers,
        "Conversation History Test",
    )

    session_id = session["id"]

    db_session.add_all([
        Message(
            conversation_id=UUID(session_id),
            role="user",
            content="Hello Nexus AI",
        ),
        Message(
            conversation_id=UUID(session_id),
            role="assistant",
            content="Hello! How can I help?",
            model_id="lightning",
            model_name="Nemotron 3.5 Lightning",
        ),
    ])

    db_session.flush()

    response = client.get(
        f"/api/sessions/{session_id}",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == session_id
    assert len(data["messages"]) == 2
    assert data["messages"][0]["role"] == "user"
    assert data["messages"][0]["content"] == "Hello Nexus AI"
    assert data["messages"][1]["role"] == "assistant"
    assert data["messages"][1]["content"] == "Hello! How can I help?"
