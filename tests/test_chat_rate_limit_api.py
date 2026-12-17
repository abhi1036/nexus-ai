
from types import SimpleNamespace

import backend.api.chat as chat_api

from tests.test_session_ownership import register_and_login


def test_chat_endpoint_enforces_user_rate_limit(
    client,
    db_session,
    monkeypatch,
):
    _, headers = register_and_login(
        client,
        "chat-rate-limit@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    route_calls = 0
    executor_calls = 0

    def fake_route_request(*, messages, model_override):
        nonlocal route_calls
        route_calls += 1
        return {"model": SimpleNamespace(id="test-model")}

    def fake_executor(**kwargs):
        nonlocal executor_calls
        executor_calls += 1

        yield {
            "type": "content",
            "content": "Mocked response.",
        }

    monkeypatch.setattr(
        chat_api,
        "route_request",
        fake_route_request,
    )
    monkeypatch.setattr(
        chat_api,
        "execute_with_fallback",
        fake_executor,
    )

    payload = {
        "messages": [
            {
                "role": "user",
                "content": "Test the chat rate limiter.",
            }
        ]
    }

    # The first ten requests should reach the model executor.
    for _ in range(10):
        response = client.post(
            "/api/chat",
            headers=headers,
            json=payload,
        )
        assert response.status_code == 200
        assert "Mocked response." in response.text

    # The eleventh request should be rejected before routing.
    response = client.post(
        "/api/chat",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 429
    assert response.json()["detail"] == (
        "Chat request limit exceeded. Please try again later."
    )
    assert int(response.headers["Retry-After"]) > 0

    assert route_calls == 10
    assert executor_calls == 10
