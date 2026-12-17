
import pytest

from backend.router.classifier import classify_task


@pytest.mark.parametrize(
    "prompt, expected",
    [
        ("Explain what an AWS VPC is", "general"),
        ("Write a Python function to sort a list", "coding"),
        ("Analyze the architecture and compare its trade-offs", "reasoning"),
        ("Debug this Python exception", "coding"),
    ],
)
def test_task_classification(prompt, expected):
    messages = [
        {
            "role": "user",
            "content": prompt,
        }
    ]

    assert classify_task(messages) == expected
