import logging
from typing import Iterator

from backend.providers.nvidia import generate_response
from backend.router.fallback import get_fallback_models

logger = logging.getLogger(__name__)


def _is_timeout_error(error: Exception) -> bool:
    """Recognize timeout types from OpenAI/httpx/httpcore without provider coupling."""
    timeout_names = {
        "APITimeoutError",
        "ConnectTimeout",
        "ReadTimeout",
        "PoolTimeout",
        "WriteTimeout",
        "TimeoutException",
    }
    current = error
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, TimeoutError) or current.__class__.__name__ in timeout_names:
            return True
        current = current.__cause__ or current.__context__
    return False


def execute_with_fallback(
    primary_model,
    messages: list[dict],
    temperature: float = 0.6,
    max_tokens: int = 2048,
    enable_thinking: bool = False,
) -> Iterator[dict]:
    candidates = [primary_model, *get_fallback_models(primary_model.id)]
    logger.info(
        "Starting model execution. Primary=%s, candidates=%s",
        primary_model.id,
        [model.id for model in candidates],
    )

    for index, model in enumerate(candidates):
        content_started = False
        provider_events = None
        try:
            logger.info("Attempting model: %s", model.id)
            provider_events = generate_response(
                model_id=model.api_model_id,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                enable_thinking=enable_thinking,
            )
            for event in provider_events:
                if event["type"] == "content":
                    content_started = True
                if event["type"] == "metrics":
                    event["model_id"] = model.id
                    event["model_name"] = model.name
                yield event

            logger.info("Model completed successfully: %s", model.id)
            return
        except GeneratorExit:
            raise
        except Exception as exc:
            logger.exception("Model execution failed: %s", model.id)
            if (
                model.id == "minimax"
                and not content_started
                and _is_timeout_error(exc)
                and index + 1 < len(candidates)
            ):
                fallback_model = candidates[index + 1]
                yield {
                    "type": "fallback",
                    "model_id": model.id,
                    "fallback_model_id": fallback_model.id,
                    "fallback_model_name": fallback_model.name,
                    "message": (
                        "MiniMax M3.1 Flash is experiencing high demand. "
                        f"Switching to {fallback_model.name}."
                    ),
                }
            if content_started:
                yield {
                    "type": "error",
                    "model_id": model.id,
                    "message": "Generation failed after streaming began.",
                    "error": "The model provider encountered an error.",
                }
                return
            if index == len(candidates) - 1:
                logger.error(
                    "All model attempts failed. Primary model: %s",
                    primary_model.id,
                )
                yield {
                    "type": "error",
                    "model_id": model.id,
                    "message": "All available model attempts failed.",
                    "error": "Unable to generate a response. Please try again later.",
                }
        finally:
            close = getattr(provider_events, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.exception("Failed to close provider iterator for model %s", model.id)
