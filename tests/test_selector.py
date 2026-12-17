
import pytest

from backend.router.selector import select_model


@pytest.mark.parametrize(
    "task, expected_model",
    [
        ("general", "lightning"),
        ("coding", "lightning"),
        ("reasoning", "ultra"),
        ("vision", "nano_omni"),
    ],
)
def test_automatic_model_selection(task, expected_model):
    model = select_model(task)
    assert model.id == expected_model


def test_manual_model_override():
    model = select_model("general", override="minimax")
    assert model.id == "minimax"


def test_invalid_model_override():
    with pytest.raises(ValueError):
        select_model("general", override="invalid_model")
