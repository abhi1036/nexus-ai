from backend.models.registry import get_all_models
from backend.providers.nvidia import (
    DEFAULT_MODEL_REQUEST_TIMEOUT_SECONDS,
    MODEL_REQUEST_TIMEOUT_SECONDS,
    get_model_request_timeout,
)


def test_every_registered_model_has_a_bounded_timeout_below_previous_90_seconds():
    for model in get_all_models():
        timeout = get_model_request_timeout(model.api_model_id)
        assert 0 < timeout < 90


def test_bolt_has_short_timeout_and_larger_models_have_reasonable_headroom():
    timeouts = {
        model.id: get_model_request_timeout(model.api_model_id)
        for model in get_all_models()
    }

    assert timeouts["bolt"] == 12
    assert timeouts["lightning"] == 20
    assert timeouts["ultra"] == 25
    assert timeouts["nano_omni"] == 20
    assert timeouts["super_vl"] == 20
    assert DEFAULT_MODEL_REQUEST_TIMEOUT_SECONDS == 20


def test_unknown_provider_model_uses_safe_default_timeout():
    assert get_model_request_timeout("nvidia/unknown-model") == 20
