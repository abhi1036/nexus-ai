
from backend.models.registry import get_model


TASK_MODEL_MAP = {
    "general": "lightning",
    "coding": "lightning",
    "reasoning": "ultra",
    "vision": "nano_omni",
}


def select_model(task: str, override: str | None = None):
    """
    Select a model based on task category.
    Manual override takes priority over automatic routing.
    """

    model_id = override or TASK_MODEL_MAP.get(task, "lightning")

    model = get_model(model_id)

    if model is None:
        raise ValueError(f"Model '{model_id}' not found in registry")

    if not model.enabled:
        raise ValueError(f"Model '{model_id}' is currently disabled")

    return model
