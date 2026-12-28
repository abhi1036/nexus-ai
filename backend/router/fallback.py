from backend.models.registry import get_model


# Ordered, model-specific recovery paths. Each fallback is filtered by the
# modalities required by the incoming user message before it can be attempted.
FALLBACK_MAP = {
    "bolt": ["lightning", "ultra"],
    "lightning": ["bolt", "ultra"],
    "ultra": ["lightning", "bolt"],
    "nano_omni": ["super_vl"],
    "super_vl": ["nano_omni"],
}


def get_fallback_models(
    primary_model_id: str,
    required_modalities: list[str] | set[str] | tuple[str, ...] | None = None,
):
    """
    Return enabled fallbacks in model-specific order.

    Only models supporting every requested modality are eligible. An audio or
    video request must never silently fall back to a text-only model.
    """
    required = set(required_modalities or {"text"})
    fallback_ids = FALLBACK_MAP.get(primary_model_id, [])
    fallback_models = []

    for model_id in fallback_ids:
        model = get_model(model_id)
        if not model or not model.enabled:
            continue
        if not required.issubset(set(model.modalities)):
            continue
        fallback_models.append(model)

    return fallback_models
