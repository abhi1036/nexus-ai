from backend.models.registry import get_model


# Ordered, model-specific recovery paths. The order reflects a practical
# capability/latency trade-off, not a claim that every fallback is equivalent.
FALLBACK_MAP = {
    "bolt": ["lightning", "minimax", "ultra"],
    "lightning": ["bolt", "minimax", "ultra"],
    "ultra": ["minimax", "lightning", "bolt"],
    "minimax": ["bolt", "lightning", "ultra", "super_vl", "nano_omni"],
    "nano_omni": ["super_vl", "minimax", "lightning"],
    "super_vl": ["nano_omni", "minimax", "lightning"],
}


def get_fallback_models(
    primary_model_id: str,
    required_modalities: list[str] | set[str] | tuple[str, ...] | None = None,
):
    """
    Return enabled fallbacks in model-specific order.

    When modalities are supplied, only models supporting every requested
    modality are eligible. An audio request must never silently fall back to
    a text-only or image-only model.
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
