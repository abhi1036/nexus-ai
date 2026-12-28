from backend.router.fallback import FALLBACK_MAP, get_fallback_models


def test_each_registered_model_has_an_ordered_fallback_chain():
    expected = {
        "bolt": ["lightning", "ultra"],
        "lightning": ["bolt", "ultra"],
        "ultra": ["lightning", "bolt"],
        "nano_omni": ["super_vl"],
        "super_vl": ["nano_omni"],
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
    assert actual == ["nano_omni"]


def test_fallbacks_preserve_video_capability():
    actual = get_fallback_models(
        "nano_omni",
        required_modalities=["text", "video"],
    )
    assert actual == []


def test_audio_request_has_no_incompatible_fallback():
    actual = get_fallback_models(
        "nano_omni",
        required_modalities=["text", "audio"],
    )
    assert actual == []


def test_fallbacks_only_contain_registered_models():
    registered = {"bolt", "lightning", "ultra", "nano_omni", "super_vl"}
    fallback_ids = {
        model.id
        for primary in FALLBACK_MAP
        for model in get_fallback_models(primary)
    }
    assert fallback_ids.issubset(registered)
    assert "minimax" not in registered
