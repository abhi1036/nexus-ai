
from unittest.mock import patch

from backend.models.registry import get_model
from backend.router.executor import execute_with_fallback


def simulated_generation(model_id, **kwargs):
    """Simulate Lightning failing and MiniMax succeeding."""

    if model_id == get_model("lightning").api_model_id:
        raise RuntimeError("Simulated rate limit error")

    if model_id == get_model("minimax").api_model_id:
        yield {
            "type": "content",
            "content": "Fallback successful!"
        }

        yield {
            "type": "metrics",
            "first_token_latency": 0.5,
            "total_time": 1.2,
            "generated_tokens": 10,
            "tokens_per_second": 8.3
        }


def test_fallback_when_primary_fails():
    messages = [
        {
            "role": "user",
            "content": "Write a Python function to reverse a string."
        }
    ]

    with patch(
        "backend.router.executor.generate_response",
        side_effect=simulated_generation
    ):
        events = list(
            execute_with_fallback(
                primary_model=get_model("lightning"),
                messages=messages
            )
        )

    content_events = [
        event for event in events
        if event["type"] == "content"
    ]

    metrics_events = [
        event for event in events
        if event["type"] == "metrics"
    ]

    assert content_events
    assert content_events[0]["content"] == "Fallback successful!"
    assert metrics_events[0]["model_id"] == "minimax"


def simulated_stream_failure(model_id, **kwargs):
    """Simulate failure after partial content has been generated."""

    if model_id == get_model("lightning").api_model_id:
        yield {
            "type": "content",
            "content": "The answer begins..."
        }

        raise RuntimeError("Simulated connection interruption")

    if model_id == get_model("minimax").api_model_id:
        yield {
            "type": "content",
            "content": "This should never appear."
        }


def test_no_fallback_after_streaming_starts():
    messages = [
        {
            "role": "user",
            "content": "Write a Python function to reverse a string."
        }
    ]

    with patch(
        "backend.router.executor.generate_response",
        side_effect=simulated_stream_failure
    ) as mock_generate:

        events = list(
            execute_with_fallback(
                primary_model=get_model("lightning"),
                messages=messages
            )
        )

    content_events = [
        event for event in events
        if event["type"] == "content"
    ]

    error_events = [
        event for event in events
        if event["type"] == "error"
    ]

    assert len(content_events) == 1
    assert content_events[0]["content"] == "The answer begins..."

    assert len(error_events) == 1
    assert error_events[0]["model_id"] == "lightning"

    # Only Lightning should have been attempted.
    assert mock_generate.call_count == 1
