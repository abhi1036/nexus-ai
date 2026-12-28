import re
from typing import Any


# These are intent cues, not model names. Classification uses the latest user
# turn only, so an earlier coding prompt does not force later turns to coding.
GREETING_PATTERN = re.compile(
    r"^(hi|hello|hey|yo)(\s+there)?[.!?\s]*$|^(thanks|thank you|thx|okay|ok|got it|good morning|good afternoon|good evening)[.!?\s]*$",
    re.IGNORECASE,
)
SIMPLE_QUESTION_PATTERN = re.compile(
    r"^(what is|what's|who is|who's|where is|where's|when is|when's|define|meaning of|what does .+ mean)\b",
    re.IGNORECASE,
)

CODE_PATTERNS = [
    # Common first-person phrasing and noun-led code requests.
    re.compile(
        r"\b(?:i\s+)?(?:need|want|would like|am looking for)\b"
        r".{0,60}\b(?:code|code snippet|snippet|implementation)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(?:code|code snippet|snippet|implementation)\s+(?:for|to)\b",
        re.IGNORECASE,
    ),
    # Direct code-artifact requests, including compact/grammatically imperfect phrasing.
    # Keep concept questions such as "What is a fallback function?" on the non-coding path.
    re.compile(
        r"\b(?:write|create|generate|build|implement|make|produce|draft)\b"
        r".{0,100}\b(?:code|function|funtion|method|class|script|program|snippet|"
        r"implementation|module|component|route|endpoint|handler|query|api)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    # Natural-language requests for code may not mention a language or use
    # standard keywords such as "write a Python function". Catch these before
    # the general-chat route, including common typo "funtion".
    re.compile(
        r"\b(?:can|could|would)\s+you\s+(?:please\s+)?"
        r"(?:give|write|create|generate|show|provide|make|build|implement)\b"
        r".{0,140}\b(?:code|function|funtion|route|endpoint|handler|"
        r"script|program|snippet|implementation|component|query|api)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(?:give|show|provide)\s+me\b.{0,120}\b"
        r"(?:code|function|funtion|route|endpoint|handler|script|"
        r"program|snippet|implementation|component|query|api)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(?:route|api route|endpoint|request handler)\b.{0,60}\b"
        r"(?:function|funtion|code|snippet|implementation)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(r"```[\w+-]*\s*[\s\S]*?```"),
    re.compile(
        r"\b(def\s+\w+\s*\(|async\s+def\s+\w+|function\s+\w+\s*\(|"
        r"class\s+\w+\s*[:({]|const\s+\w+\s*=|SELECT\s+.+\s+FROM\s+)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(debug|traceback|syntaxerror|referenceerror|typeerror|indentationerror|"
        r"compilation error|stack trace|build failed|test failed|pytest failure)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(write|create|implement|generate|debug|fix|refactor|review|"
        r"optimi[sz]e|test|complete|convert|migrate)\b"
        r".{0,100}\b(code|function|class|script|program|python|javascript|"
        r"typescript|java|react|component|sql|query|api endpoint|"
        r"algorithm|backend|frontend|website|web app|mobile app|application|"
        r"server|service|database schema|dockerfile|terraform|cloudformation|regex)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(code|function|class|script|program|python|javascript|typescript|"
        r"react component|sql query|api endpoint)\b.{0,100}"
        r"\b(debug|fix|refactor|review|write|implement|optimi[sz]e|test|"
        r"complete|convert|migrate)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(my code|this code|the following code|code snippet|programming task|"
        r"unit test|pytest|npm run|traceback)\b",
        re.IGNORECASE,
    ),
]

REASONING_PATTERNS = [
    re.compile(
        r"\b(analy[sz]e|compare|evaluate|assess|investigate|diagnose|"
        r"trade[- ]?offs?|pros and cons|root cause|step by step|"
        r"reason through|derive|prove|proof|multi[- ]step|"
        r"complex reasoning|deep dive|in depth|system design|"
        r"architecture|scalable design|design a system|"
        r"strategic plan|long[- ]term plan|make a plan|create a roadmap|"
        r"complex topic|complex problem|challenging problem|"
        r"prioritize these options|decision framework)\b",
        re.IGNORECASE,
    ),
]

AUDIO_TYPES = {
    "audio",
    "audio_url",
    "input_audio",
    "input_audio_buffer",
    "audio_data",
    "input_audio_chunk",
}
VIDEO_TYPES = {
    "video",
    "video_url",
    "input_video",
    "video_frame",
    "video_frames",
}
IMAGE_TYPES = {
    "image",
    "image_url",
    "input_image",
}


def _latest_user_message(messages: list[dict]) -> dict | None:
    for message in reversed(messages):
        if message.get("role") == "user":
            return message
    return None


def extract_user_text(messages: list[dict]) -> str:
    """Extract text from the latest user turn, including multimodal text parts."""
    message = _latest_user_message(messages)
    if message is None:
        return ""

    content = message.get("content", "")
    if isinstance(content, str):
        return content.strip()

    if isinstance(content, list):
        text_parts = []
        for item in content:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type", "")).lower()
            if item_type in {"text", "input_text"}:
                value = item.get("text", item.get("input_text", ""))
                if isinstance(value, str):
                    text_parts.append(value)
        return " ".join(text_parts).strip()

    if isinstance(content, dict):
        value = content.get("text")
        return value.strip() if isinstance(value, str) else ""

    return ""


def get_required_modalities(messages: list[dict]) -> list[str]:
    """Return modalities required by the latest user turn for safe fallback."""
    message = _latest_user_message(messages)
    required = {"text"}
    if message is None:
        return sorted(required)

    content: Any = message.get("content", "")
    if not isinstance(content, list):
        return sorted(required)

    for item in content:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type", "")).lower()
        if item_type in AUDIO_TYPES:
            required.add("audio")
        elif item_type in VIDEO_TYPES:
            required.add("video")
        elif item_type in IMAGE_TYPES:
            required.add("image")

    return sorted(required)


def classify_task(messages: list[dict]) -> str:
    """
    Classify the latest user request for automatic model routing.

    Priority: audio/video, image, code work, complex reasoning, short
    conversational/factual questions, then general assistance.
    """
    modalities = set(get_required_modalities(messages))
    if "audio" in modalities or "video" in modalities:
        return "multimodal"
    if "image" in modalities:
        return "vision"

    text = extract_user_text(messages)
    if not text:
        return "general"

    # Ignore polite conversational lead-ins without losing the intent of the
    # actual request, e.g. "Thanks, what is a VPC?" or "Okay, debug this code".
    text = re.sub(
        r"^(thanks|thank you|okay|ok|got it|sure)[,;:]\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    if any(pattern.search(text) for pattern in CODE_PATTERNS):
        return "coding"

    if any(pattern.search(text) for pattern in REASONING_PATTERNS):
        return "reasoning"

    normalized = re.sub(r"\s+", " ", text).strip()
    word_count = len(normalized.split())
    if GREETING_PATTERN.fullmatch(normalized):
        return "simple_chat"
    if word_count <= 12 and SIMPLE_QUESTION_PATTERN.match(normalized):
        return "simple_chat"

    return "general"
