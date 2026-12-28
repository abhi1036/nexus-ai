import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select

from backend.sessions.models import Conversation, Message
from backend.usage.models import UsageEvent
from tests.test_session_ownership import register_and_login, create_session


def test_chat_summarizes_old_history_and_records_all_model_usage(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "context-long-chat@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    session = create_session(client, headers, "Long context management test")
    conversation_id = session["id"]

    db_session.add_all(
        [
            Message(
                conversation_id=UUID(conversation_id),
                role="user" if index % 2 == 0 else "assistant",
                content=f"Historical turn {index}: " + ("details " * 250),
            )
            for index in range(130)
        ]
    )
    db_session.flush()

    summarized_batches = []

    def fake_summarize(existing_summary, batch):
        summarized_batches.append(batch)
        return (
            f"Conversation memory updated after batch {len(summarized_batches)}.",
            12000,
            300,
        )

    captured = {}

    def fake_executor(**kwargs):
        captured["messages"] = kwargs["messages"]
        captured["max_tokens"] = kwargs["max_tokens"]
        yield {"type": "content", "content": "The conversation is ready to continue."}
        yield {
            "type": "metrics",
            "model_id": "bolt",
            "model_name": "Nemotron 3.5 Bolt E4B",
            "prompt_tokens": 42000,
            "completion_tokens": 11,
            "first_token_latency": 0.2,
            "total_time": 0.6,
        }

    monkeypatch.setattr(chat_api, "summarize_history", fake_summarize)
    monkeypatch.setattr(chat_api, "execute_with_fallback", fake_executor)

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation_id,
            "model": "bolt",
            "max_tokens": 2048,
            "messages": [
                {"role": "user", "content": "Continue with the important decisions."}
            ],
        },
    )

    assert response.status_code == 200
    assert "The conversation is ready to continue." in response.text

    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: {")
    ]
    context_event = next(event for event in events if event["type"] == "context")

    assert context_event["context_window_tokens"] == 65536
    assert context_event["summary_used"] is True
    assert context_event["history_messages_included"] < 130
    assert len(summarized_batches) >= 1
    assert captured["max_tokens"] <= 2048
    assert any(
        message.get("role") == "system"
        and "CONVERSATION MEMORY" in message.get("content", "")
        for message in captured["messages"]
    )

    conversation = db_session.scalar(
        select(Conversation).where(Conversation.id == UUID(conversation_id))
    )
    assert conversation.context_summary.startswith("Conversation memory updated")
    assert conversation.summary_message_count > 0

    usage_events = db_session.scalars(
        select(UsageEvent).where(UsageEvent.user_id == conversation.user_id)
    ).all()
    assert sum(1 for event in usage_events if event.usage_type == "summary") == len(summarized_batches)
    assert sum(1 for event in usage_events if event.usage_type == "chat") == 1

    detail = client.get(f"/api/sessions/{conversation_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["messages"][-1]["role"] == "assistant"


def test_chat_rejects_prompt_when_rolling_user_token_budget_is_exhausted(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api
    from backend.usage.models import UsageReservation
    from backend.users.models import User

    user, headers = register_and_login(
        client,
        "context-quota@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    monkeypatch.setenv("USER_DAILY_TOKEN_LIMIT", "100")

    reservation = UsageReservation(
        user_id=UUID(user["id"]),
        reserved_tokens=100,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db_session.add(reservation)
    db_session.commit()

    executor_called = False

    def fake_executor(**kwargs):
        nonlocal executor_called
        executor_called = True
        yield {"type": "content", "content": "should not run"}

    monkeypatch.setattr(chat_api, "execute_with_fallback", fake_executor)

    response = client.post(
        "/api/chat",
        headers=headers,
        json={"messages": [{"role": "user", "content": "Hello"}]},
    )

    assert response.status_code == 429
    assert executor_called is False
    assert response.headers.get("retry-after")


def test_usage_records_are_private_to_the_authenticated_user(
    client,
    db_session,
    monkeypatch,
):
    from uuid import UUID

    import backend.api.chat as chat_api
    from backend.usage.service import record_usage

    user_a, headers_a = register_and_login(
        client,
        "usage-private-a@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    user_b, _ = register_and_login(
        client,
        "usage-private-b@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    record_usage(
        db_session,
        user_id=UUID(user_a["id"]),
        conversation_id=None,
        model_id="bolt",
        model_name="Nemotron Bolt",
        prompt_tokens=100,
        completion_tokens=20,
    )
    record_usage(
        db_session,
        user_id=UUID(user_b["id"]),
        conversation_id=None,
        model_id="ultra",
        model_name="Nemotron Ultra",
        prompt_tokens=5000,
        completion_tokens=800,
    )
    db_session.commit()

    response = client.get("/api/usage/me", headers=headers_a)
    assert response.status_code == 200
    assert response.json()["daily_used_tokens"] == 120
