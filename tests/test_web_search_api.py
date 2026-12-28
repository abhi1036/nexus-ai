import json

from tests.test_session_ownership import register_and_login


def test_current_news_chat_injects_research_and_streams_sources(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "web-search-chat@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    captured = {}

    search_result = {
        "status": "completed",
        "reason": None,
        "query": "What is the latest tech news today?",
        "searched_at": "2026-12-28T12:00:00+00:00",
        "cached": False,
        "sources": [
            {
                "title": "Technology announcement",
                "url": "https://example.com/technology-announcement",
                "published_date": "2026-12-28",
                "content": "A verified source snippet about a technology announcement.",
            }
        ],
    }

    def fake_search(query):
        captured["query"] = query
        return search_result

    def fake_executor(**kwargs):
        captured["messages"] = kwargs["messages"]
        yield {"type": "content", "content": "Here is the latest update."}
        yield {
            "type": "metrics",
            "model_id": "lightning",
            "model_name": "Nemotron 3.5 Lightning",
            "prompt_tokens": 20,
            "completion_tokens": 8,
            "first_token_latency": 0.1,
            "total_time": 0.4,
        }

    monkeypatch.setattr(chat_api, "search_web", fake_search)
    monkeypatch.setattr(chat_api, "execute_with_fallback", fake_executor)

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "messages": [
                {
                    "role": "user",
                    "content": "What is the latest tech news today?",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert captured["query"] == "What is the latest tech news today?"
    assert "LIVE WEB RESEARCH CONTEXT" in captured["messages"][0]["content"]
    assert "https://example.com/technology-announcement" in captured["messages"][0]["content"]
    assert captured["messages"][-1]["role"] == "user"

    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: {")
    ]
    search_event = next(event for event in events if event["type"] == "web_search")

    assert search_event["status"] == "completed"
    assert search_event["sources"] == [
        {
            "title": "Technology announcement",
            "url": "https://example.com/technology-announcement",
            "published_date": "2026-12-28",
        }
    ]
    assert any(event["type"] == "content" for event in events)
    assert "data: [DONE]" in response.text


def test_current_news_chat_without_key_streams_search_unavailable_notice(
    client,
    db_session,
    monkeypatch,
):
    import backend.api.chat as chat_api

    _, headers = register_and_login(
        client,
        "web-search-disabled@example.com",
        db_session=db_session,
        monkeypatch=monkeypatch,
    )

    captured = {}

    def no_key_search(query):
        return {
            "status": "unavailable",
            "reason": "not_configured",
            "query": query,
            "searched_at": "2026-12-28T12:00:00+00:00",
            "sources": [],
            "cached": False,
        }

    def fake_executor(**kwargs):
        captured["messages"] = kwargs["messages"]
        yield {"type": "content", "content": "Live web search is not configured yet."}
        yield {
            "type": "metrics",
            "model_id": "lightning",
            "model_name": "Nemotron 3.5 Lightning",
            "prompt_tokens": 18,
            "completion_tokens": 10,
            "first_token_latency": 0.1,
            "total_time": 0.3,
        }

    monkeypatch.setattr(chat_api, "search_web", no_key_search)
    monkeypatch.setattr(chat_api, "execute_with_fallback", fake_executor)

    response = client.post(
        "/api/chat",
        headers=headers,
        json={
            "messages": [
                {
                    "role": "user",
                    "content": "What is the latest AI news?",
                }
            ],
        },
    )

    assert response.status_code == 200
    assert "not configured" in captured["messages"][0]["content"].lower()
    assert '"status": "unavailable"' in response.text
