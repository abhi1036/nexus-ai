import pytest

from backend.router.router import route_request


@pytest.mark.parametrize(
    "prompt, expected_task, expected_model",
    [
        ("Explain what an AWS VPC is", "general", "lightning"),
        (
            "Write a Python function to reverse a string",
            "coding",
            "ultra",
        ),
        ("create a code for fallback funtion", "coding", "ultra"),
        ("Write a Solidity fallback function that accepts Ether", "coding", "ultra"),
        (
            "can you give me a route funtion code",
            "coding",
            "ultra",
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

    result = route_request(messages, model_override="ultra")

    assert result["model_id"] == "ultra"
    assert result["automatic"] is False


def test_removed_model_cannot_be_routed():
    messages = [{"role": "user", "content": "Explain AWS VPC"}]

    with pytest.raises(ValueError, match="not found"):
        route_request(messages, model_override="minimax")
