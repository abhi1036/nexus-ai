import pytest

from backend.models.registry import get_all_models, get_model
from backend.router.selector import select_model


@pytest.mark.parametrize(
    "task, expected_model",
    [
        ("simple_chat", "bolt"),
        ("general", "lightning"),
        ("coding", "ultra"),
        ("reasoning", "ultra"),
        ("vision", "super_vl"),
        ("multimodal", "nano_omni"),
    ],
)
def test_automatic_model_selection(task, expected_model):
    assert select_model(task).id == expected_model


def test_manual_model_override():
    assert select_model("general", override="ultra").id == "ultra"


def test_removed_model_cannot_be_selected_manually():
    with pytest.raises(ValueError, match="not found"):
        select_model("general", override="minimax")


def test_only_five_models_are_registered():
    assert {model.id for model in get_all_models()} == {
        "bolt", "lightning", "ultra", "nano_omni", "super_vl"
    }
    assert get_model("minimax") is None


def test_invalid_model_override():
    with pytest.raises(ValueError):
        select_model("general", override="invalid_model")
