from unittest.mock import patch

from backend.models.registry import get_model
from backend.router.executor import execute_with_fallback
from backend.router.model_cooldown import clear_all_model_cooldowns


def simulated_generation(model_id, **kwargs):
    """Simulate Lightning and Bolt failing before Ultra succeeds."""

    if model_id in {
        get_model("bolt").api_model_id,
        get_model("lightning").api_model_id,
    }:
        raise RuntimeError("Simulated rate limit error")

    if model_id == get_model("ultra").api_model_id:
        yield {
            "type": "content",
            "content": "Fallback successful!",
        }
        yield {
            "type": "metrics",
            "first_token_latency": 0.5,
            "total_time": 1.2,
            "generated_tokens": 10,
            "tokens_per_second": 8.3,
        }


def test_fallback_when_primary_fails():
    messages = [
        {
            "role": "user",
            "content": "Write a Python function to reverse a string.",
        }
    ]

    with patch(
        "backend.router.executor.generate_response",
        side_effect=simulated_generation,
    ):
        events = list(
            execute_with_fallback(
                primary_model=get_model("lightning"),
                messages=messages,
            )
        )

    content_events = [event for event in events if event["type"] == "content"]
    metrics_events = [event for event in events if event["type"] == "metrics"]

    assert content_events
    assert content_events[0]["content"] == "Fallback successful!"
    assert metrics_events[0]["model_id"] == "ultra"


def simulated_stream_failure(model_id, **kwargs):
    """Simulate failure after partial content has been generated."""

    if model_id == get_model("lightning").api_model_id:
        yield {"type": "content", "content": "The answer begins..."}
        raise RuntimeError("Simulated connection interruption")

    if model_id == get_model("bolt").api_model_id:
        yield {"type": "content", "content": "This should never appear."}


def test_no_fallback_after_streaming_starts():
    messages = [
        {
            "role": "user",
            "content": "Write a Python function to reverse a string.",
        }
    ]

    with patch(
        "backend.router.executor.generate_response",
        side_effect=simulated_stream_failure,
    ) as mock_generate:
        events = list(
            execute_with_fallback(
                primary_model=get_model("lightning"),
                messages=messages,
            )
        )

    content_events = [event for event in events if event["type"] == "content"]
    error_events = [event for event in events if event["type"] == "error"]

    assert len(content_events) == 1
    assert content_events[0]["content"] == "The answer begins..."
    assert len(error_events) == 1
    assert error_events[0]["model_id"] == "lightning"
    assert "not available right now" in error_events[0]["message"].lower()
    assert mock_generate.call_count == 1


def test_primary_timeout_announces_fallback_and_uses_next_model():
    clear_all_model_cooldowns()
    try:
        def simulated_generation(model_id, **kwargs):
            if model_id == get_model("ultra").api_model_id:
                raise TimeoutError("Primary model did not respond in time")

            if model_id == get_model("lightning").api_model_id:
                yield {"type": "content", "content": "Lightning fallback response."}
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
                    primary_model=get_model("ultra"),
                    messages=[{"role": "user", "content": "Explain a tricky concept"}],
                )
            )

        fallback_events = [event for event in events if event["type"] == "fallback"]
        content_events = [event for event in events if event["type"] == "content"]
        metrics_events = [event for event in events if event["type"] == "metrics"]

        assert len(fallback_events) == 1
        assert fallback_events[0]["fallback_model_id"] == "lightning"
        assert "not available right now" in fallback_events[0]["message"].lower()
        assert "timed out" in fallback_events[0]["message"].lower()
        assert content_events[0]["content"] == "Lightning fallback response."
        assert metrics_events[0]["model_id"] == "lightning"
    finally:
        clear_all_model_cooldowns()


class SimulatedNotFoundError(RuntimeError):
    status_code = 404


def test_provider_404_cools_down_model_and_uses_fallback_without_repeating_failure():
    clear_all_model_cooldowns()
    calls = []

    def simulated_generation(model_id, **kwargs):
        calls.append(model_id)
        if model_id == get_model("ultra").api_model_id:
            raise SimulatedNotFoundError("Model endpoint not found")
        if model_id == get_model("lightning").api_model_id:
            yield {"type": "content", "content": "Lightning fallback response."}
            yield {
                "type": "metrics",
                "first_token_latency": 0.4,
                "total_time": 1.1,
                "prompt_tokens": 12,
                "completion_tokens": 8,
            }

    messages = [{"role": "user", "content": "Create a code for a fallback function"}]

    try:
        with patch(
            "backend.router.executor.generate_response",
            side_effect=simulated_generation,
        ):
            first_events = list(
                execute_with_fallback(primary_model=get_model("ultra"), messages=messages)
            )
            second_events = list(
                execute_with_fallback(primary_model=get_model("ultra"), messages=messages)
            )

        assert calls == [
            get_model("ultra").api_model_id,
            get_model("lightning").api_model_id,
            get_model("lightning").api_model_id,
        ]
        first_fallback = next(event for event in first_events if event["type"] == "fallback")
        second_fallback = next(event for event in second_events if event["type"] == "fallback")
        assert "HTTP 404" in first_fallback["message"]
        assert "cooldown" in second_fallback["message"].lower()
        assert "not available right now" in second_fallback["message"].lower()
        assert any(event["type"] == "content" for event in first_events)
        assert any(event["type"] == "content" for event in second_events)
    finally:
        clear_all_model_cooldowns()


def test_timeout_cools_down_primary_and_skips_it_on_next_request():
    clear_all_model_cooldowns()
    calls = []

    def simulated_generation(model_id, **kwargs):
        calls.append(model_id)
        if model_id == get_model("ultra").api_model_id:
            raise TimeoutError("Provider stream timed out")
        if model_id == get_model("lightning").api_model_id:
            yield {"type": "content", "content": "Lightning handled the request."}
            yield {
                "type": "metrics",
                "first_token_latency": 0.2,
                "total_time": 0.8,
                "prompt_tokens": 10,
                "completion_tokens": 6,
            }

    messages = [{"role": "user", "content": "Explain a complicated topic"}]
    try:
        with patch(
            "backend.router.executor.generate_response",
            side_effect=simulated_generation,
        ):
            first_events = list(
                execute_with_fallback(primary_model=get_model("ultra"), messages=messages)
            )
            second_events = list(
                execute_with_fallback(primary_model=get_model("ultra"), messages=messages)
            )

        assert calls == [
            get_model("ultra").api_model_id,
            get_model("lightning").api_model_id,
            get_model("lightning").api_model_id,
        ]
        fallback_messages = [
            event["message"]
            for event in second_events
            if event["type"] == "fallback"
        ]
        assert len(fallback_messages) == 1
        assert "not available right now" in fallback_messages[0].lower()
        assert "cooldown" in fallback_messages[0].lower()
    finally:
        clear_all_model_cooldowns()
