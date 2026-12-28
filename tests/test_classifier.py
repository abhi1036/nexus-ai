import pytest

from backend.router.classifier import classify_task, get_required_modalities


@pytest.mark.parametrize(
    "prompt, expected",
    [
        ("Hi there", "simple_chat"),
        ("What is an AWS VPC?", "simple_chat"),
        ("Explain how an AWS VPC works with a practical example", "general"),
        ("Write a Python function to sort a list", "coding"),
        ("create a code for fallback funtion", "coding"),
        ("I need code for a Solidity fallback function", "coding"),
        ("I want a code snippet for a retry handler", "coding"),
        ("Code for a fallback function in Solidity", "coding"),
        ("Make a fallback function that logs incoming Ether", "coding"),
        ("Can you write code for an API route?", "coding"),
        ("I would like an implementation of a binary search function", "coding"),
        ("Create a code for a fallback function", "coding"),
        ("Write a Solidity fallback function that accepts Ether", "coding"),
        ("Create a FastAPI route for user login", "coding"),
        ("Generate a SQL query to find duplicate email addresses", "coding"),
        ("What is a Solidity fallback function?", "simple_chat"),
        ("How does the Solidity fallback function work?", "general"),
        ("What is the purpose of a fallback function?", "simple_chat"),
        ("Explain when a fallback function gets called", "general"),
        ("Explain the difference between receive and fallback functions in Solidity", "general"),
        ("Can you give me a route function code?", "coding"),
        ("can you give me a route funtion code", "coding"),
        ("Give me code for a FastAPI route", "coding"),
        ("Show me an API endpoint implementation", "coding"),
        ("Debug this Python exception", "coding"),
        ("Analyze the architecture and compare its trade-offs", "reasoning"),
        ("Help me design a scalable backend architecture", "reasoning"),
        ("Summarize this article in five bullet points", "general"),
    ],
)
def test_task_classification(prompt, expected):
    messages = [{"role": "user", "content": prompt}]
    assert classify_task(messages) == expected


def test_latest_user_turn_controls_automatic_classification():
    messages = [
        {"role": "user", "content": "Write a Python function to sort a list"},
        {"role": "assistant", "content": "Here is the function..."},
        {"role": "user", "content": "Thanks, what is a VPC?"},
    ]
    assert classify_task(messages) == "simple_chat"


@pytest.mark.parametrize(
    "content, expected_task, expected_modalities",
    [
        (
            [
                {"type": "text", "text": "What is in this picture?"},
                {"type": "image_url", "image_url": {"url": "https://example.com/image.png"}},
            ],
            "vision",
            ["image", "text"],
        ),
        (
            [
                {"type": "input_audio", "input_audio": {"data": "..." }},
            ],
            "multimodal",
            ["audio", "text"],
        ),
        (
            [
                {"type": "text", "text": "Summarize this clip"},
                {"type": "video_url", "video_url": {"url": "https://example.com/video.mp4"}},
            ],
            "multimodal",
            ["text", "video"],
        ),
    ],
)
def test_multimodal_task_detection(content, expected_task, expected_modalities):
    messages = [{"role": "user", "content": content}]
    assert classify_task(messages) == expected_task
    assert get_required_modalities(messages) == expected_modalities
