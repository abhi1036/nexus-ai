"""In-process cooldown for model endpoints rejected as not found by the provider."""

from threading import RLock
import time


# A 404 is not a transient overload: repeatedly hitting the same model endpoint
# on every chat request adds latency without changing the result. Recheck after
# five minutes so a provider-side recovery is picked up automatically.
MODEL_NOT_FOUND_COOLDOWN_SECONDS = 300

_lock = RLock()
_unavailable_until: dict[str, tuple[float, int]] = {}


def get_model_cooldown(model_id: str) -> tuple[int, int] | None:
    """Return (HTTP status, remaining seconds) while a model is cooling down."""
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
    """Temporarily suppress a provider model endpoint after a hard 404."""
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


def get_error_status_code(error: Exception) -> int | None:
    """Read an HTTP status from OpenAI SDK or compatible provider exceptions."""
    status_code = getattr(error, "status_code", None)
    if status_code is None:
        response = getattr(error, "response", None)
        status_code = getattr(response, "status_code", None)

    try:
        return int(status_code) if status_code is not None else None
    except (TypeError, ValueError):
        return None


def should_cooldown_model(error: Exception) -> bool:
    """Only quarantine model-specific 404 responses, not transient failures."""
    return get_error_status_code(error) == 404
