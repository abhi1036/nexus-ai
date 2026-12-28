
from unittest.mock import patch

from backend.models.registry import get_model
from backend.router.executor import execute_with_fallback


def simulated_generation(model_id, **kwargs):
    """Simulate Lightning failing and MiniMax succeeding."""

    if model_id in {
        get_model("bolt").api_model_id,
        get_model("lightning").api_model_id,
    }:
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



def test_minimax_timeout_announces_high_demand_and_falls_back_to_bolt():
    def simulated_generation(model_id, **kwargs):
        if model_id == get_model("minimax").api_model_id:
            raise TimeoutError("MiniMax upstream did not respond in time")

        if model_id == get_model("bolt").api_model_id:
            yield {
                "type": "content",
                "content": "Lightning fallback response.",
            }
            yield {
                "type": "metrics",
                "first_token_latency": 0.4,
                "total_time": 1.1,
                "prompt_tokens": 12,
                "completion_tokens": 8,
            }

    with patch(
        "backend.router.executor.generate_response",
        side_effect=simulated_generation,
    ):
        events = list(
            execute_with_fallback(
                primary_model=get_model("minimax"),
                messages=[{"role": "user", "content": "Hello"}],
            )
        )

    fallback_events = [event for event in events if event["type"] == "fallback"]
    content_events = [event for event in events if event["type"] == "content"]
    metrics_events = [event for event in events if event["type"] == "metrics"]

    assert len(fallback_events) == 1
    assert fallback_events[0]["fallback_model_id"] == "bolt"
    assert "high demand" in fallback_events[0]["message"].lower()
    assert content_events[0]["content"] == "Lightning fallback response."
    assert metrics_events[0]["model_id"] == "bolt"
