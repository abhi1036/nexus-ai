
import logging

from fastapi import APIRouter, HTTPException

from backend.models.registry import (
    get_all_models,
    get_model,
    get_models_by_capability,
    get_models_by_modality,
)


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/models", tags=["Models"])


@router.get("/")
def list_models():
    models = get_all_models()

    logger.debug("Model registry requested. Total models: %s", len(models))

    return {
        "total": len(models),
        "models": models,
    }


@router.get("/{model_id}")
def model_details(model_id: str):
    model = get_model(model_id)

    if not model:
        logger.warning("Unknown model ID requested: %s", model_id)

        raise HTTPException(
            status_code=404,
            detail="Model not found",
        )

    return model


@router.get("/filter/capability/{capability}")
def filter_by_capability(capability: str):
    logger.debug("Filtering models by capability: %s", capability)

    return get_models_by_capability(capability)


@router.get("/filter/modality/{modality}")
def filter_by_modality(modality: str):
    logger.debug("Filtering models by modality: %s", modality)

    return get_models_by_modality(modality)
