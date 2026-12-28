from backend.models.registry import get_model


# Auto has a distinct default for each task type so all registered models can
# participate naturally; no model is selected merely because it appears first.
TASK_MODEL_MAP = {
    "simple_chat": "bolt",
    "general": "lightning",
    "coding": "minimax",
    "reasoning": "ultra",
    "vision": "super_vl",
    "multimodal": "nano_omni",
}


def select_model(task: str, override: str | None = None):
    """
    Select the best-fit model for a classified task.

    A manual model override takes priority over automatic routing.
    """
    model_id = override or TASK_MODEL_MAP.get(task, "lightning")
    model = get_model(model_id)

    if model is None:
        raise ValueError(f"Model '{model_id}' not found in registry")

    if not model.enabled:
        raise ValueError(f"Model '{model_id}' is currently disabled")

    return model
