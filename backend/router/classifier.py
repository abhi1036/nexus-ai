
import re


TASK_KEYWORDS = {
    "coding": [
        "code", "python", "javascript", "programming",
        "debug", "error", "exception", "function",
        "class", "algorithm", "sql", "api",
        "write a program", "fix this code",
        "explain this code", "implement"
    ],

    "reasoning": [
        "analyze", "analyse", "compare", "evaluate",
        "step by step", "why does", "trade-off",
        "tradeoff", "architecture", "design a system",
        "solve this problem", "complex",
        "pros and cons", "root cause"
    ]
}


def extract_user_text(messages: list[dict]) -> str:
    """Extract the latest user message as text."""

    for message in reversed(messages):
        if message.get("role") != "user":
            continue

        content = message.get("content", "")

        if isinstance(content, str):
            return content.lower()

        if isinstance(content, list):
            text_parts = []

            for item in content:
                if item.get("type") == "text":
                    text_parts.append(item.get("text", ""))

            return " ".join(text_parts).lower()

    return ""


def classify_task(messages: list[dict]) -> str:
    """Classify a request into a task category."""

    # Check whether the latest user message contains an image.
    for message in reversed(messages):
        if message.get("role") != "user":
            continue

        content = message.get("content", "")

        if isinstance(content, list):
            for item in content:
                if item.get("type") in ["image_url", "image"]:
                    return "vision"

        break

    text = extract_user_text(messages)

    if not text:
        return "general"

    # Coding detection
    for keyword in TASK_KEYWORDS["coding"]:
        if re.search(r"\b" + re.escape(keyword) + r"\b", text):
            return "coding"

    # Reasoning detection
    for keyword in TASK_KEYWORDS["reasoning"]:
        if keyword in text:
            return "reasoning"

    return "general"
