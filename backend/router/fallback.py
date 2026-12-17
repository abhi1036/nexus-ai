
from backend.models.registry import get_model


FALLBACK_MAP = {
    "bolt": ["lightning", "minimax"],
    "lightning": ["minimax", "bolt"],
    "ultra": ["lightning", "minimax"],
    "minimax": ["lightning", "bolt"],
    "nano_omni": ["super_vl"],
    "super_vl": ["nano_omni"],
}


def get_fallback_models(primary_model_id: str):
    """
    Return enabled fallback models for a primary model.
    """

    fallback_ids = FALLBACK_MAP.get(primary_model_id, [])

    fallback_models = []

    for model_id in fallback_ids:
        model = get_model(model_id)

        if model and model.enabled:
            fallback_models.append(model)

    return fallback_models
