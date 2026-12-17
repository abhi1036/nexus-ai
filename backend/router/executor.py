import logging
from typing import Iterator

from backend.providers.nvidia import generate_response
from backend.router.fallback import get_fallback_models

logger = logging.getLogger(__name__)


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
        except Exception:
            logger.exception("Model execution failed: %s", model.id)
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
