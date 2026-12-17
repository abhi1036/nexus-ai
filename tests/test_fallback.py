
from backend.router.fallback import get_fallback_models


def test_fallback_configuration():
    expected = {
        "bolt": ["lightning", "minimax"],
        "lightning": ["minimax", "bolt"],
        "ultra": ["lightning", "minimax"],
        "minimax": ["lightning", "bolt"],
        "nano_omni": ["super_vl"],
        "super_vl": ["nano_omni"],
    }

    for primary, expected_models in expected.items():
        actual = [
            model.id for model in get_fallback_models(primary)
        ]

        assert actual == expected_models


def test_no_glm_in_fallbacks():
    model_ids = [
        model.id
        for primary in [
            "bolt", "lightning", "ultra",
            "minimax", "nano_omni", "super_vl"
        ]
        for model in get_fallback_models(primary)
    ]

    assert "glm" not in model_ids
