import logging
from typing import Iterator

from backend.providers.nvidia import generate_response
from backend.router.classifier import get_required_modalities
from backend.router.fallback import get_fallback_models
from backend.router.model_cooldown import (
    clear_model_cooldown,
    get_cooldown_seconds,
    get_error_reason,
    get_error_status_code,
    get_model_cooldown,
    mark_model_unavailable,
)

logger = logging.getLogger(__name__)


def _fallback_event(model, fallback_model, status_code=None, cooldown=None):
    if cooldown is not None:
        unavailable_status, remaining_seconds = cooldown
        if unavailable_status == 404:
            detail = "its NVIDIA endpoint recently returned HTTP 404"
        elif unavailable_status == 408:
            detail = "its request recently timed out"
        elif unavailable_status == 429:
            detail = "it was recently rate limited"
        elif unavailable_status >= 500:
            detail = "its provider recently returned a server error"
        else:
            detail = "a recent provider request failed"
        message = (
            f"{model.name} is not available right now ({detail}; "
            f"cooldown has {remaining_seconds}s remaining). "
            f"Switching to {fallback_model.name}."
        )
    elif status_code == 404:
        message = (
            f"{model.name} is not available right now "
            f"(NVIDIA returned HTTP 404). Switching to {fallback_model.name}."
        )
    elif status_code == 408:
        message = (
            f"{model.name} is not available right now "
            f"(the request timed out). Switching to {fallback_model.name}."
        )
    elif status_code == 429:
        message = (
            f"{model.name} is not available right now "
            f"(the provider is rate limiting it). Switching to {fallback_model.name}."
        )
    else:
        message = (
            f"{model.name} is not available right now. "
            f"Switching to {fallback_model.name}."
        )

    return {
        "type": "fallback",
        "model_id": model.id,
        "fallback_model_id": fallback_model.id,
        "fallback_model_name": fallback_model.name,
        "message": message,
    }


def execute_with_fallback(
    primary_model,
    messages: list[dict],
    temperature: float = 0.6,
    max_tokens: int = 2048,
    enable_thinking: bool = False,
) -> Iterator[dict]:
    required_modalities = get_required_modalities(messages)
    fallback_models = get_fallback_models(
        primary_model.id,
        required_modalities=required_modalities,
    )
    candidates = [primary_model, *fallback_models]

    # Skip endpoints recently known to be unavailable so one slow provider
    # cannot repeatedly delay the user's next chat message.
    cooldowns = {
        model.id: get_model_cooldown(model.id)
        for model in candidates
    }
    available_candidates = [
        model for model in candidates if cooldowns[model.id] is None
    ]

    logger.info(
        "Starting model execution. Primary=%s, modalities=%s, candidates=%s, "
        "available=%s",
        primary_model.id,
        required_modalities,
        [model.id for model in candidates],
        [model.id for model in available_candidates],
    )

    if not available_candidates:
        remaining_seconds = min(
            cooldown[1]
            for cooldown in cooldowns.values()
            if cooldown is not None
        )
        yield {
            "type": "error",
            "model_id": primary_model.id,
            "message": (
                f"{primary_model.name} is not available right now, and all "
                "compatible fallback models are also temporarily unavailable. "
                f"Please retry in about {remaining_seconds} seconds."
            ),
            "error": "No compatible model endpoint is currently available.",
        }
        return

    primary_cooldown = cooldowns[primary_model.id]
    if primary_cooldown is not None:
        logger.warning(
            "Skipping primary model %s during cooldown (%ss remaining)",
            primary_model.id,
            primary_cooldown[1],
        )
        yield _fallback_event(
            primary_model,
            available_candidates[0],
            cooldown=primary_cooldown,
        )

    for index, model in enumerate(available_candidates):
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

            clear_model_cooldown(model.id)
            logger.info("Model completed successfully: %s", model.id)
            return
        except GeneratorExit:
            raise
        except Exception as error:
            logger.exception("Model execution failed: %s", model.id)

            status_code = get_error_status_code(error)
            cooldown_seconds = get_cooldown_seconds(error)
            if cooldown_seconds is not None:
                mark_model_unavailable(
                    model.id,
                    status_code or 503,
                    cooldown_seconds=cooldown_seconds,
                )
                logger.warning(
                    "Model %s entered a %ss cooldown after %s",
                    model.id,
                    cooldown_seconds,
                    get_error_reason(error),
                )

            # Once content has reached the client, silently switching models
            # would mix two answers. Still cool down the failed endpoint so
            # the next user request can route around it.
            if content_started:
                yield {
                    "type": "error",
                    "model_id": model.id,
                    "status_code": status_code,
                    "message": (
                        f"{model.name} is not available right now. "
                        "Its response stream stopped unexpectedly. Please retry "
                        "and Nexus AI will try another model."
                    ),
                    "error": "The model provider interrupted the response stream.",
                }
                return

            if index + 1 < len(available_candidates):
                fallback_model = available_candidates[index + 1]
                yield _fallback_event(
                    model,
                    fallback_model,
                    status_code=status_code,
                )
                continue

            logger.error(
                "All compatible model attempts failed. Primary model: %s",
                primary_model.id,
            )
            yield {
                "type": "error",
                "model_id": model.id,
                "status_code": status_code,
                "message": (
                    f"{model.name} is not available right now, and no compatible "
                    "fallback model could complete this request. Please try again shortly."
                ),
                "error": "Unable to generate a response.",
            }
            return
        finally:
            close = getattr(provider_events, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.exception(
                        "Failed to close provider iterator for model %s",
                        model.id,
                    )
