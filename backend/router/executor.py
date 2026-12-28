import logging
from typing import Iterator

from backend.providers.nvidia import generate_response
from backend.router.classifier import get_required_modalities
from backend.router.fallback import get_fallback_models
from backend.router.model_cooldown import (
    MODEL_NOT_FOUND_COOLDOWN_SECONDS,
    clear_model_cooldown,
    get_error_status_code,
    get_model_cooldown,
    mark_model_unavailable,
    should_cooldown_model,
)

logger = logging.getLogger(__name__)


def _fallback_event(model, fallback_model, status_code=None, cooldown=None):
    if cooldown is not None:
        unavailable_status, remaining_seconds = cooldown
        message = (
            f"{model.name} was skipped during its HTTP 404 cooldown because NVIDIA returned HTTP "
            f"{unavailable_status} recently. Retrying it in about "
            f"{remaining_seconds} seconds. Switching to {fallback_model.name}."
        )
    elif status_code == 404:
        message = (
            f"NVIDIA returned HTTP 404 for the {model.name} model endpoint. "
            f"Switching to {fallback_model.name}."
        )
    else:
        message = (
            f"{model.name} is temporarily unavailable. "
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

    # Filter models already known to return 404 before making provider calls.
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
        yield {
            "type": "error",
            "model_id": primary_model.id,
            "message": (
                "All compatible model endpoints are currently cooling down "
                "after NVIDIA returned HTTP 404. Please retry shortly."
            ),
            "error": "No available model endpoint.",
        }
        return

    primary_cooldown = cooldowns[primary_model.id]
    if primary_cooldown is not None:
        logger.warning(
            "Skipping primary model %s during provider 404 cooldown (%ss remaining)",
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

            if content_started:
                yield {
                    "type": "error",
                    "model_id": model.id,
                    "message": "Generation failed after streaming began.",
                    "error": "The model provider encountered an error.",
                }
                return

            status_code = get_error_status_code(error)
            if should_cooldown_model(error):
                mark_model_unavailable(model.id, status_code or 404)
                logger.warning(
                    "Model %s entered a %ss cooldown after provider HTTP 404",
                    model.id,
                    MODEL_NOT_FOUND_COOLDOWN_SECONDS,
                )

            if index + 1 < len(available_candidates):
                fallback_model = available_candidates[index + 1]
                yield _fallback_event(
                    model,
                    fallback_model,
                    status_code=status_code,
                )
                continue

            if not fallback_models and len(required_modalities) > 1:
                error_message = (
                    "This model is unavailable, and no enabled fallback "
                    "supports all requested input types: "
                    + ", ".join(required_modalities)
                    + "."
                )
            elif status_code == 404:
                error_message = (
                    "NVIDIA returned HTTP 404 for the selected model endpoint, "
                    "and no compatible fallback is available."
                )
            else:
                error_message = (
                    "All compatible model attempts failed. Please try again later."
                )

            logger.error(
                "All compatible model attempts failed. Primary model: %s",
                primary_model.id,
            )
            yield {
                "type": "error",
                "model_id": model.id,
                "status_code": status_code,
                "message": error_message,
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
