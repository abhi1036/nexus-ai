from backend.router.fallback import FALLBACK_MAP, get_fallback_models


def test_each_model_has_a_distinct_ordered_fallback_chain():
    expected = {
        "bolt": ["lightning", "minimax", "ultra"],
        "lightning": ["bolt", "minimax", "ultra"],
        "ultra": ["minimax", "lightning", "bolt"],
        "minimax": ["bolt", "lightning", "ultra", "super_vl", "nano_omni"],
        "nano_omni": ["super_vl", "minimax", "lightning"],
        "super_vl": ["nano_omni", "minimax", "lightning"],
    }

    assert FALLBACK_MAP == expected
    for primary, expected_models in expected.items():
        assert [
            model.id for model in get_fallback_models(primary)
        ] == expected_models


def test_fallbacks_preserve_image_capability():
    actual = [
        model.id
        for model in get_fallback_models(
            "super_vl",
            required_modalities=["text", "image"],
        )
    ]
    assert actual == ["nano_omni", "minimax"]


def test_fallbacks_preserve_video_capability():
    actual = [
        model.id
        for model in get_fallback_models(
            "nano_omni",
            required_modalities=["text", "video"],
        )
    ]
    assert actual == ["minimax"]


def test_audio_request_has_no_incompatible_fallback():
    actual = get_fallback_models(
        "nano_omni",
        required_modalities=["text", "audio"],
    )
    assert actual == []


def test_no_glm_in_fallbacks():
    model_ids = [
        model.id
        for primary in FALLBACK_MAP
        for model in get_fallback_models(primary)
    ]
    assert "glm" not in model_ids
