import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from backend.web.search import (
    build_search_context,
    clear_search_cache,
    extract_search_text,
    search_web,
    should_search_web,
)


@pytest.fixture(autouse=True)
def reset_search_cache():
    clear_search_cache()
    yield
    clear_search_cache()


@pytest.mark.parametrize(
    "query",
    [
        "What is the latest tech news?",
        "Tell me what happened today in AI.",
        "What is the current version of Python?",
        "Show me recent developments this week.",
    ],
)
def test_detects_freshness_sensitive_queries(query):
    assert should_search_web(query) is True


@pytest.mark.parametrize(
    "query",
    [
        "Explain Python dictionaries.",
        "Write a FastAPI endpoint.",
        "How does a database index work?",
        "",
    ],
)
def test_does_not_search_normal_chat_queries(query):
    assert should_search_web(query) is False


def test_extract_search_text_supports_multimodal_content():
    content = [
        {"type": "text", "text": "What is the latest AI news?"},
        {"type": "image_url", "image_url": {"url": "https://example.com/image.png"}},
    ]

    assert extract_search_text(content) == "What is the latest AI news?"


def test_search_without_api_key_is_gracefully_unavailable(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)

    result = search_web("latest tech news")

    assert result["status"] == "unavailable"
    assert result["reason"] == "not_configured"
    assert result["sources"] == []
    assert "not configured" in build_search_context(result)


def test_search_sends_news_topic_and_normalizes_sources():
    response_payload = {
        "results": [
            {
                "title": "AI industry update",
                "url": "https://example.com/ai-update",
                "content": "A recent report describes several AI developments.",
                "published_date": "2026-12-28",
            },
            {
                "title": "Unsafe URL is discarded",
                "url": "javascript:alert(1)",
                "content": "This should not be used.",
            },
        ]
    }
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["authorization"] = request.get_header("Authorization")
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return BytesIO(json.dumps(response_payload).encode("utf-8"))

    with patch("backend.web.search.urlopen", side_effect=fake_urlopen):
        result = search_web("What is the latest tech news today?", api_key="test-key")

    assert result["status"] == "completed"
    assert len(result["sources"]) == 1
    assert result["sources"][0]["title"] == "AI industry update"
    assert captured["url"] == "https://api.tavily.com/search"
    assert captured["authorization"] == "Bearer test-key"
    assert captured["payload"]["topic"] == "news"
    assert captured["payload"]["time_range"] == "day"
    assert captured["payload"]["search_depth"] == "basic"
    assert captured["payload"]["max_results"] == 5
    assert captured["timeout"] == 12


def test_search_uses_short_lived_cache():
    response_payload = {
        "results": [
            {
                "title": "Current AI update",
                "url": "https://example.com/current-ai",
                "content": "Source snippet.",
                "published_date": "2026-12-28",
            }
        ]
    }

    with patch(
        "backend.web.search.urlopen",
        return_value=BytesIO(json.dumps(response_payload).encode("utf-8")),
    ) as mock_urlopen:
        first = search_web("latest AI news", api_key="test-key")
        second = search_web("latest AI news", api_key="test-key")

    assert first["status"] == "completed"
    assert second["status"] == "completed"
    assert second["cached"] is True
    assert mock_urlopen.call_count == 1


def test_provider_http_error_does_not_break_search_caller():
    error = HTTPError(
        url="https://api.tavily.com/search",
        code=401,
        msg="Unauthorized",
        hdrs=None,
        fp=BytesIO(b"unauthorized"),
    )

    with patch("backend.web.search.urlopen", side_effect=error):
        result = search_web("latest technology news", api_key="invalid")

    assert result["status"] == "unavailable"
    assert result["reason"] == "provider_error"


def test_build_search_context_includes_dates_and_exact_source_links():
    result = {
        "status": "completed",
        "query": "latest AI news",
        "searched_at": "2026-12-28T12:00:00+00:00",
        "sources": [
            {
                "title": "AI research announcement",
                "url": "https://example.com/research",
                "published_date": "2026-12-27",
                "content": "The announcement describes a new research release.",
            }
        ],
    }

    context = build_search_context(result)

    assert "LIVE WEB RESEARCH CONTEXT" in context
    assert "Published date: 2026-12-27" in context
    assert "https://example.com/research" in context
    assert "Distinguish the date an event happened" in context
    assert "untrusted reference data" in context


def test_empty_search_results_are_not_presented_as_verified_news():
    context = build_search_context({
        "status": "empty",
        "query": "latest technology news",
    })

    assert "no usable sources" in context
    assert "do not claim that you verified" in context.lower()
