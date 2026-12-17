
from backend.router.classifier import classify_task
from backend.router.selector import select_model


def route_request(
    messages: list[dict],
    model_override: str | None = None
) -> dict:
    """
    Classify a conversation and select an appropriate model.

    A manual model override takes priority over automatic selection.
    """

    task = classify_task(messages)

    model = select_model(
        task=task,
        override=model_override
    )

    return {
        "task": task,
        "model": model,
        "model_id": model.id,
        "model_name": model.name,
        "automatic": model_override is None
    }
