import pytest

from backend.router.selector import select_model


@pytest.mark.parametrize(
    "task, expected_model",
    [
        ("simple_chat", "bolt"),
        ("general", "lightning"),
        ("coding", "minimax"),
        ("reasoning", "ultra"),
        ("vision", "super_vl"),
        ("multimodal", "nano_omni"),
    ],
)
def test_automatic_model_selection(task, expected_model):
    assert select_model(task).id == expected_model


def test_manual_model_override():
    assert select_model("general", override="minimax").id == "minimax"


def test_invalid_model_override():
    with pytest.raises(ValueError):
        select_model("general", override="invalid_model")
