"""In-process cooldowns for provider model endpoints that are temporarily unavailable."""

from threading import RLock
import time


# A 404 is usually a missing/unavailable model endpoint. Retry it less often.
MODEL_NOT_FOUND_COOLDOWN_SECONDS = 300
# Timeouts and provider 5xx responses are often transient overloads.
MODEL_TRANSIENT_COOLDOWN_SECONDS = 45
# A rate-limited model should be skipped briefly before another attempt.
MODEL_RATE_LIMIT_COOLDOWN_SECONDS = 30

_lock = RLock()
_unavailable_until: dict[str, tuple[float, int]] = {}


def get_model_cooldown(model_id: str) -> tuple[int, int] | None:
    """Return (failure status, remaining seconds) while a model is cooling down."""
    now = time.monotonic()
    with _lock:
        entry = _unavailable_until.get(model_id)
        if entry is None:
            return None

        expires_at, status_code = entry
        remaining = expires_at - now
        if remaining <= 0:
            _unavailable_until.pop(model_id, None)
            return None

        return status_code, max(1, int(remaining + 0.999))


def mark_model_unavailable(
    model_id: str,
    status_code: int,
    cooldown_seconds: int = MODEL_NOT_FOUND_COOLDOWN_SECONDS,
) -> None:
    """Temporarily suppress a model after a provider failure."""
    with _lock:
        _unavailable_until[model_id] = (
            time.monotonic() + max(1, cooldown_seconds),
            status_code,
        )


def clear_model_cooldown(model_id: str) -> None:
    """Clear a model's cooldown after a successful provider response."""
    with _lock:
        _unavailable_until.pop(model_id, None)


def clear_all_model_cooldowns() -> None:
    """Clear cooldown state; intended for deterministic test isolation."""
    with _lock:
        _unavailable_until.clear()


def _exception_names(error: Exception) -> set[str]:
    """Include wrapped causes so SDK timeout/connection errors are recognized."""
    names = set()
    current = error
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        names.add(type(current).__name__.lower())
        current = current.__cause__ or current.__context__
    return names


def get_error_status_code(error: Exception) -> int | None:
    """Read an HTTP status or map transport failures to useful synthetic codes."""
    status_code = getattr(error, "status_code", None)
    if status_code is None:
        response = getattr(error, "response", None)
        status_code = getattr(response, "status_code", None)

    try:
        if status_code is not None:
            return int(status_code)
    except (TypeError, ValueError):
        pass

    names = _exception_names(error)
    if isinstance(error, TimeoutError) or any("timeout" in name for name in names):
        return 408
    if any("connection" in name for name in names):
        return 503
    return None


def get_cooldown_seconds(error: Exception) -> int | None:
    """Choose a cooldown only for endpoint availability or transient transport failures."""
    status_code = get_error_status_code(error)

    if status_code == 404:
        return MODEL_NOT_FOUND_COOLDOWN_SECONDS
    if status_code == 429:
        return MODEL_RATE_LIMIT_COOLDOWN_SECONDS
    if status_code in (408, 425) or (
        status_code is not None and 500 <= status_code <= 599
    ):
        return MODEL_TRANSIENT_COOLDOWN_SECONDS

    names = _exception_names(error)
    if any("timeout" in name or "connection" in name for name in names):
        return MODEL_TRANSIENT_COOLDOWN_SECONDS
    return None


def get_error_reason(error: Exception) -> str:
    """Return a user-safe reason without exposing provider response details."""
    status_code = get_error_status_code(error)
    if status_code == 404:
        return "NVIDIA could not find the model endpoint"
    if status_code == 408:
        return "the request timed out"
    if status_code == 429:
        return "the model is being rate limited"
    if status_code is not None and status_code >= 500:
        return "the model provider returned a server error"
    if status_code == 425:
        return "the model provider is temporarily overloaded"
    names = _exception_names(error)
    if any("connection" in name for name in names):
        return "the connection to the model provider failed"
    return "the model provider request failed"


def should_cooldown_model(error: Exception) -> bool:
    """Return whether this failure should temporarily suppress the model."""
    return get_cooldown_seconds(error) is not None
