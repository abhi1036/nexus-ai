
from dataclasses import dataclass, field


@dataclass
class ModelConfig:
    id: str
    name: str
    provider: str
    api_model_id: str
    capabilities: list[str] = field(default_factory=list)
    modalities: list[str] = field(default_factory=list)
    primary_use: str = "general"
    enabled: bool = True
    verified: bool = False


MODELS: dict[str, ModelConfig] = {

    "bolt": ModelConfig(
        id="bolt",
        name="Nemotron 3.5 Bolt E4B",
        provider="nvidia",
        api_model_id="nvidia/nemotron-3.5-bolt-e4b",
        capabilities=["chat", "reasoning", "tool_calling"],
        modalities=["text"],
        primary_use="simple_chat",
    ),

    "lightning": ModelConfig(
        id="lightning",
        name="Nemotron 3.5 Lightning 30B",
        provider="nvidia",
        api_model_id="nvidia/nemotron-3.5-lightning-30b-a3b",
        capabilities=["chat", "reasoning", "agents"],
        modalities=["text"],
        primary_use="general_chat",
    ),

    "ultra": ModelConfig(
        id="ultra",
        name="Nemotron 3 Ultra 550B",
        provider="nvidia",
        api_model_id="nvidia/nemotron-3-ultra-550b-a55b",
        capabilities=["reasoning", "coding", "planning", "agents"],
        modalities=["text"],
        primary_use="complex_reasoning",
    ),

    "nano_omni": ModelConfig(
        id="nano_omni",
        name="Nemotron 3 Nano Omni 30B",
        provider="nvidia",
        api_model_id="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        capabilities=["chat", "vision", "audio", "video", "reasoning"],
        modalities=["text", "image", "audio", "video"],
        primary_use="multimodal",
        verified=True,
    ),

    "super_vl": ModelConfig(
        id="super_vl",
        name="Nemotron 3.5 Super VL 120B",
        provider="nvidia",
        api_model_id="nvidia/nemotron-3.5-super-vl-120b-a12b",
        capabilities=["chat", "reasoning", "coding", "vision"],
        modalities=["text", "image"],
        primary_use="vision_reasoning",
    ),

    "minimax": ModelConfig(
        id="minimax",
        name="MiniMax M3.1 Flash",
        # Third-party MiniMax model served through NVIDIA NIM.
        provider="nvidia",
        api_model_id="minimaxai/minimax-m3.1-flash",
        capabilities=["chat", "coding", "agents", "reasoning", "vision"],
        modalities=["text", "image", "video"],
        primary_use="coding",
    ),

}


def get_model(model_id: str) -> ModelConfig | None:
    return MODELS.get(model_id)


def get_all_models() -> list[ModelConfig]:
    return list(MODELS.values())


def get_models_by_capability(capability: str) -> list[ModelConfig]:
    return [
        model
        for model in MODELS.values()
        if capability in model.capabilities and model.enabled
    ]


def get_models_by_modality(modality: str) -> list[ModelConfig]:
    return [
        model
        for model in MODELS.values()
        if modality in model.modalities and model.enabled
    ]
