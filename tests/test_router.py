
import pytest

from backend.router.router import route_request


@pytest.mark.parametrize(
    "prompt, expected_task, expected_model",
    [
        ("Explain what an AWS VPC is", "general", "lightning"),
        (
            "Write a Python function to reverse a string",
            "coding",
            "lightning",
        ),
        (
            "Analyze this architecture and compare its trade-offs",
            "reasoning",
            "ultra",
        ),
    ],
)
def test_automatic_routing(prompt, expected_task, expected_model):
    messages = [{"role": "user", "content": prompt}]

    result = route_request(messages)

    assert result["task"] == expected_task
    assert result["model_id"] == expected_model
    assert result["automatic"] is True


def test_manual_model_override():
    messages = [{"role": "user", "content": "Explain AWS VPC"}]

    result = route_request(messages, model_override="minimax")

    assert result["model_id"] == "minimax"
    assert result["automatic"] is False
