from tests.test_session_ownership import (
    register_and_login,
    create_session
)


def test_cross_user_chat_is_rejected_before_model_execution(
    client,
    db_session,
    monkeypatch
):
    import backend.api.chat as chat_api

    _, headers_a = register_and_login(
        client,
        "chatowner@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    _, headers_b = register_and_login(
        client,
        "chatattacker@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch
    )

    session = create_session(
        client,
        headers_a,
        "Account A Private Chat"
    )

    executor_called = False

    def fake_executor(*args, **kwargs):
        nonlocal executor_called
        executor_called = True
        raise AssertionError(
            "Model executor must not run for unauthorized sessions."
        )

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor
    )

    response = client.post(
        "/api/chat",
        headers=headers_b,
        json={
            "session_id": session["id"],
            "messages": [
                {
                    "role": "user",
                    "content": "Access this private conversation."
                }
            ]
        }
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found."
    assert executor_called is False


def test_successful_chat_stream_persists_messages_and_metrics(
    client,
    db_session,
    monkeypatch,
):
    import json

    import backend.api.chat as chat_api
    from backend.sessions.models import Conversation, Message
    from sqlalchemy import select

    _, headers = register_and_login(
        client,
        "chat-success@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    conversation = create_session(
        client,
        headers,
        "Successful Chat Integration",
    )

    captured = {}

    def fake_executor(**kwargs):
        captured.update(kwargs)

        yield {
            "type": "content",
            "content": "Hello from the mocked model.",
        }

        yield {
            "type": "metrics",
            "model_id": "lightning",
            "model_name": "Nemotron 3.5 Lightning",
            "prompt_tokens": 12,
            "completion_tokens": 7,
            "first_token_latency": 0.25,
            "total_time": 0.8,
        }

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "messages": [
                {
                    "role": "user",
                    "content": "Hello Nexus AI.",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "text/event-stream"
    )

    assert "Hello from the mocked model." in response.text
    assert "data: [DONE]" in response.text

    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: {")
    ]

    assert any(
        event["type"] == "content"
        for event in events
    )

    assert any(
        event["type"] == "metrics"
        for event in events
    )

    assert captured["messages"] == [
        {
            "role": "user",
            "content": "Hello Nexus AI.",
        }
    ]

    conversation_record = db_session.scalar(
        select(Conversation).where(
            Conversation.id == conversation["id"]
        )
    )

    assert conversation_record is not None

    messages = db_session.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation_record.id
        )
        .order_by(Message.created_at)
    ).all()

    assert len(messages) == 2

    user_message = next(
        message for message in messages
        if message.role == "user"
    )

    assistant_message = next(
        message for message in messages
        if message.role == "assistant"
    )

    assert user_message.content == "Hello Nexus AI."
    assert assistant_message.content == (
        "Hello from the mocked model."
    )

    assert assistant_message.model_id == "lightning"
    assert assistant_message.model_name == (
        "Nemotron 3.5 Lightning"
    )
    assert assistant_message.prompt_tokens == 12
    assert assistant_message.completion_tokens == 7
    assert assistant_message.first_token_latency == 0.25
    assert assistant_message.total_time == 0.8


def test_chat_reuses_previous_conversation_history(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "chat-history@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    conversation = create_session(
        client,
        headers,
        "Chat History Integration",
    )

    captured_contexts = []

    def fake_executor(**kwargs):
        captured_contexts.append(kwargs["messages"])

        response_number = len(captured_contexts)

        yield {
            "type": "content",
            "content": f"Assistant response {response_number}",
        }

        yield {
            "type": "metrics",
            "model_id": "lightning",
            "model_name": "Nemotron 3.5 Lightning",
            "prompt_tokens": 20,
            "completion_tokens": 5,
            "first_token_latency": 0.2,
            "total_time": 0.5,
        }

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    # First message.
    first_response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "messages": [
                {
                    "role": "user",
                    "content": "My favorite language is Python.",
                }
            ],
        },
    )

    assert first_response.status_code == 200
    assert "Assistant response 1" in first_response.text

    # Second message in the same conversation.
    second_response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "messages": [
                {
                    "role": "user",
                    "content": "What is my favorite language?",
                }
            ],
        },
    )

    assert second_response.status_code == 200
    assert "Assistant response 2" in second_response.text

    # Verify the first request context.
    assert captured_contexts[0] == [
        {
            "role": "user",
            "content": "My favorite language is Python.",
        }
    ]

    # Verify previous history is included in the second request.
    assert captured_contexts[1] == [
        {
            "role": "user",
            "content": "My favorite language is Python.",
        },
        {
            "role": "assistant",
            "content": "Assistant response 1",
        },
        {
            "role": "user",
            "content": "What is my favorite language?",
        },
    ]

    # Verify both exchanges were persisted.
    from sqlalchemy import select
    from backend.sessions.models import Message

    messages = db_session.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation["id"]
        )
        .order_by(Message.created_at)
    ).all()

    assert len(messages) == 4

    assert [message.role for message in messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]

    assert messages[0].content == (
        "My favorite language is Python."
    )

    assert messages[1].content == "Assistant response 1"

    assert messages[2].content == (
        "What is my favorite language?"
    )

    assert messages[3].content == "Assistant response 2"


def test_chat_preserves_system_prompt(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "system-prompt@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    conversation = create_session(
        client,
        headers,
        "System Prompt Integration",
    )

    captured = {}

    def fake_executor(**kwargs):
        captured.update(kwargs)

        yield {
            "type": "content",
            "content": "I will follow your instructions.",
        }

        yield {
            "type": "metrics",
            "model_id": "lightning",
            "model_name": "Nemotron 3.5 Lightning",
            "prompt_tokens": 15,
            "completion_tokens": 8,
            "first_token_latency": 0.2,
            "total_time": 0.6,
        }

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "messages": [
                {
                    "role": "system",
                    "content": "Answer only in concise bullet points.",
                },
                {
                    "role": "user",
                    "content": "Explain Linux permissions.",
                },
            ],
        },
    )

    assert response.status_code == 200
    assert "I will follow your instructions." in response.text

    assert captured["messages"] == [
        {
            "role": "system",
            "content": "Answer only in concise bullet points.",
        },
        {
            "role": "user",
            "content": "Explain Linux permissions.",
        },
    ]

    # System prompts must not be persisted as conversation messages.
    from sqlalchemy import select
    from backend.sessions.models import Message

    saved_messages = db_session.scalars(
        select(Message).where(
            Message.conversation_id == conversation["id"]
        )
    ).all()

    assert len(saved_messages) == 2
    assert all(
        message.role in ("user", "assistant")
        for message in saved_messages
    )


def test_chat_manual_model_override(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "model-override@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    conversation = create_session(
        client,
        headers,
        "Manual Model Override",
    )

    captured = {}

    def fake_executor(**kwargs):
        captured.update(kwargs)

        yield {
            "type": "content",
            "content": "Response from Bolt.",
        }

        yield {
            "type": "metrics",
            "model_id": "bolt",
            "model_name": "Nemotron 3.5 Bolt E4B",
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "first_token_latency": 0.15,
            "total_time": 0.4,
        }

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "model": "bolt",
            "messages": [
                {
                    "role": "user",
                    "content": "Hello Nexus AI.",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert "Response from Bolt." in response.text

    assert captured["primary_model"].id == "bolt"
    assert captured["primary_model"].name == (
        "Nemotron 3.5 Bolt E4B"
    )


def test_chat_generation_failure_does_not_save_assistant_response(
    client,
    db_session,
    monkeypatch,
):
    import json

    import backend.api.chat as chat_api
    from backend.sessions.models import Message
    from sqlalchemy import select

    _, headers = register_and_login(
        client,
        "chat-failure@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    conversation = create_session(
        client,
        headers,
        "Generation Failure Test",
    )

    def fake_executor(**kwargs):
        yield {
            "type": "error",
            "message": "Model generation failed.",
            "error": "Provider unavailable.",
        }

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "messages": [
                {
                    "role": "user",
                    "content": "Explain Kubernetes.",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert "data: [DONE]" in response.text

    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: {")
    ]

    assert any(
        event["type"] == "error"
        for event in events
    )

    messages = db_session.scalars(
        select(Message).where(
            Message.conversation_id == conversation["id"]
        )
    ).all()

    assert len(messages) == 1
    assert messages[0].role == "user"
    assert messages[0].content == "Explain Kubernetes."


def test_chat_stream_interruption_does_not_save_partial_assistant_response(
    client,
    db_session,
    monkeypatch,
):
    import json

    import backend.api.chat as chat_api
    from backend.sessions.models import Message
    from sqlalchemy import select

    _, headers = register_and_login(
        client,
        "chat-interruption@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    conversation = create_session(
        client,
        headers,
        "Streaming Interruption Test",
    )

    def fake_executor(**kwargs):
        yield {
            "type": "content",
            "content": "This is incomplete",
        }

        raise ConnectionError("Simulated connection interruption")

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "messages": [
                {
                    "role": "user",
                    "content": "Explain distributed systems.",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert "This is incomplete" in response.text
    assert "data: [DONE]" in response.text

    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: {")
    ]

    assert any(
        event["type"] == "error"
        for event in events
    )

    messages = db_session.scalars(
        select(Message).where(
            Message.conversation_id == conversation["id"]
        )
    ).all()

    assert len(messages) == 1
    assert messages[0].role == "user"
    assert messages[0].content == (
        "Explain distributed systems."
    )


def test_chat_assistant_persistence_failure_returns_safe_error(
    client,
    db_session,
    monkeypatch,
):
    import json

    import backend.api.chat as chat_api
    from backend.sessions.models import Message
    from sqlalchemy import select

    _, headers = register_and_login(
        client,
        "chat-save-failure@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    conversation = create_session(
        client,
        headers,
        "Assistant Persistence Failure",
    )

    def fake_executor(**kwargs):
        yield {
            "type": "content",
            "content": "Generated answer.",
        }

        yield {
            "type": "metrics",
            "model_id": "lightning",
            "model_name": "Nemotron 3.5 Lightning",
        }

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    from sqlalchemy.orm import Session

    original_commit = Session.commit

    def controlled_commit(session):
        if any(
            isinstance(item, Message) and item.role == "assistant"
            for item in session.new
        ):
            raise RuntimeError("Simulated database failure.")

        original_commit(session)

    monkeypatch.setattr(Session, "commit", controlled_commit)

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "messages": [
                {
                    "role": "user",
                    "content": "Test persistence failure.",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert "Generated answer." in response.text
    assert "data: [DONE]" in response.text

    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: {")
    ]

    assert any(
        event.get("error") == "Message persistence failed."
        for event in events
    )

    messages = db_session.scalars(
        select(Message).where(
            Message.conversation_id == conversation["id"]
        )
    ).all()

    assert len(messages) == 1
    assert messages[0].role == "user"


def test_stateless_chat_does_not_persist_messages(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "stateless-chat@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    captured = {}

    def fake_executor(**kwargs):
        captured.update(kwargs)

        yield {
            "type": "content",
            "content": "Stateless response.",
        }

    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "messages": [
                {
                    "role": "user",
                    "content": "Temporary question.",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert "Stateless response." in response.text
    assert "data: [DONE]" in response.text

    assert captured["messages"] == [
        {
            "role": "user",
            "content": "Temporary question.",
        }
    ]

    from sqlalchemy import select
    from backend.sessions.models import Message

    saved_messages = db_session.scalars(
        select(Message)
    ).all()

    assert saved_messages == []


def test_chat_rejects_request_without_user_message(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "missing-user-message@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "messages": [
                {
                    "role": "system",
                    "content": "You are a helpful assistant.",
                }
            ],
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "At least one user message is required."
    )


def test_chat_rejects_invalid_manual_model(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "invalid-model@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "model": "unknown-model",
            "messages": [
                {
                    "role": "user",
                    "content": "Hello Nexus AI.",
                }
            ],
        },
    )

    assert response.status_code == 400


def test_chat_rejects_invalid_message_role(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "invalid-role@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "messages": [
                {
                    "role": "administrator",
                    "content": "Invalid role",
                },
                {
                    "role": "user",
                    "content": "Hello",
                },
            ],
        },
    )

    assert response.status_code == 422


def test_chat_rejects_message_without_content(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "missing-content@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "messages": [
                {
                    "role": "user",
                },
            ],
        },
    )

    assert response.status_code == 422


def test_chat_rejects_null_user_content(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "null-content@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "messages": [
                {
                    "role": "user",
                    "content": None,
                },
            ],
        },
    )

    assert response.status_code == 422


def test_chat_releases_request_database_session_before_streaming(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "chat-db-release@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    conversation = create_session(
        client,
        headers,
        "Database Connection Release",
    )

    request_session_closed = False
    original_close = db_session.close

    def tracked_close(*args, **kwargs):
        nonlocal request_session_closed
        request_session_closed = True
        return original_close(*args, **kwargs)

    monkeypatch.setattr(db_session, "close", tracked_close)

    def fake_executor(**kwargs):
        assert request_session_closed, (
            "The request-scoped database session must be released before "
            "the model stream starts."
        )
        yield {
            "type": "content",
            "content": "The request connection was released.",
        }
        yield {
            "type": "metrics",
            "model_id": "super_vl",
            "model_name": "Nemotron 3.5 Super VL 120B",
            "prompt_tokens": 8,
            "completion_tokens": 6,
            "first_token_latency": 0.2,
            "total_time": 0.7,
        }

    monkeypatch.setattr(chat_api, "execute_with_fallback", fake_executor)

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "session_id": conversation["id"],
            "model": "super_vl",
            "messages": [
                {
                    "role": "user",
                    "content": "Switch models without losing this conversation.",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert "The request connection was released." in response.text
    assert "data: [DONE]" in response.text

    detail = client.get(
        f"/api/sessions/{conversation['id']}",
        headers=headers,
    )
    assert detail.status_code == 200
    assert [message["role"] for message in detail.json()["messages"]] == [
        "user",
        "assistant",
    ]
    assert detail.json()["messages"][1]["model_id"] == "super_vl"
