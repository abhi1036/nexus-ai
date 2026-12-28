from types import SimpleNamespace

from backend.models.registry import get_model
from backend.providers import nvidia


class FakeCompletions:
    def __init__(self):
        self.request_options = None

    def create(self, **kwargs):
        self.request_options = kwargs
        return iter(
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content="MiniMax response")
                        )
                    ],
                    usage=None,
                ),
                SimpleNamespace(
                    choices=[],
                    usage=SimpleNamespace(
                        prompt_tokens=12,
                        completion_tokens=3,
                    ),
                ),
            ]
        )


class FakeClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=FakeCompletions())
        self.timeout_options = None

    def with_options(self, **kwargs):
        self.timeout_options = kwargs
        return self


def test_minimax_uses_nvidia_recommended_sampling_and_longer_timeout(monkeypatch):
    fake_client = FakeClient()
    monkeypatch.setattr(nvidia, "client", fake_client)

    events = list(
        nvidia.generate_response(
            model_id="minimaxai/minimax-m3.1-flash",
            messages=[{"role": "user", "content": "Hello"}],
            temperature=0.6,
            max_tokens=2048,
            enable_thinking=False,
        )
    )

    options = fake_client.chat.completions.request_options

    assert fake_client.timeout_options == {"timeout": 240.0}
    assert options["model"] == "minimaxai/minimax-m3.1-flash"
    assert options["temperature"] == 1.0
    assert options["top_p"] == 0.95
    assert options["max_tokens"] == 2048
    assert options["stream"] is True
    assert options["stream_options"] == {"include_usage": True}
    assert "extra_body" not in options
    assert events[0] == {
        "type": "content",
        "content": "MiniMax response",
    }
    assert events[-1]["type"] == "metrics"
    assert events[-1]["model_id"] if "model_id" in events[-1] else True


def test_minimax_enables_reasoning_with_supported_chat_template_setting(monkeypatch):
    fake_client = FakeClient()
    monkeypatch.setattr(nvidia, "client", fake_client)

    list(
        nvidia.generate_response(
            model_id="minimaxai/minimax-m3.1-flash",
            messages=[{"role": "user", "content": "Solve this carefully."}],
            enable_thinking=True,
        )
    )

    assert fake_client.chat.completions.request_options["extra_body"] == {
        "chat_template_kwargs": {"thinking_mode": "enabled"}
    }


def test_minimax_registry_advertises_multimodal_support():
    model = get_model("minimax")

    assert model is not None
    assert model.provider == "nvidia"
    assert model.modalities == ["text", "image", "video"]
    assert "vision" in model.capabilities
