import logging
import os
import time
from pathlib import Path
from typing import Iterator

from openai import OpenAI

from backend.core.environment import load_app_environment

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_app_environment(PROJECT_ROOT / ".env")

api_key = os.getenv("NVIDIA_API_KEY")
if not api_key:
    raise RuntimeError("NVIDIA_API_KEY is not configured.")

# Read timeouts are inactivity limits between streamed chunks. Keep the
# unreliable/small Bolt endpoint especially short, while allowing the larger
# reasoning and multimodal endpoints slightly more time to produce a token.
DEFAULT_MODEL_REQUEST_TIMEOUT_SECONDS = 20
MODEL_REQUEST_TIMEOUT_SECONDS = {
    "nvidia/nemotron-3.5-bolt-e4b": 12,
    "nvidia/nemotron-3.5-lightning-30b-a3b": 20,
    "nvidia/nemotron-3-ultra-550b-a55b": 25,
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": 20,
    "nvidia/nemotron-3.5-super-vl-120b-a12b": 20,
}

client = OpenAI(
    base_url=os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
    api_key=api_key,
    timeout=DEFAULT_MODEL_REQUEST_TIMEOUT_SECONDS,
    max_retries=0,
)


def get_model_request_timeout(model_id: str) -> int:
    """Return the streaming read timeout for a provider model ID."""
    return MODEL_REQUEST_TIMEOUT_SECONDS.get(
        model_id,
        DEFAULT_MODEL_REQUEST_TIMEOUT_SECONDS,
    )


def generate_response(
    model_id: str,
    messages: list[dict],
    temperature: float = 0.6,
    max_tokens: int = 2048,
    enable_thinking: bool = False,
) -> Iterator[dict]:
    start_time = time.perf_counter()
    first_token_time = None
    content_chunks = 0
    completion_tokens = None
    prompt_tokens = None
    stream = None
    timeout_seconds = get_model_request_timeout(model_id)
    request_client = client.with_options(timeout=timeout_seconds)

    request_options = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
        "extra_body": {
            "chat_template_kwargs": {"enable_thinking": enable_thinking}
        },
    }

    logger.info(
        "Starting NVIDIA generation for model %s (read_timeout=%ss)",
        model_id,
        timeout_seconds,
    )
    try:
        stream = request_client.chat.completions.create(**request_options)
        logger.info("NVIDIA stream connection established for model %s", model_id)

        for chunk in stream:
            if chunk.usage is not None:
                completion_tokens = chunk.usage.completion_tokens
                prompt_tokens = chunk.usage.prompt_tokens
            if not chunk.choices:
                continue
            content = chunk.choices[0].delta.content
            if isinstance(content, str) and content:
                if first_token_time is None:
                    first_token_time = time.perf_counter()
                content_chunks += 1
                yield {"type": "content", "content": content}

    except GeneratorExit:
        raise
    except Exception:
        logger.exception("NVIDIA generation failed for model %s", model_id)
        raise
    finally:
        close = getattr(stream, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                logger.exception("Failed to close NVIDIA stream for model %s", model_id)

    end_time = time.perf_counter()
    elapsed = end_time - start_time
    first_token_latency = (
        first_token_time - start_time if first_token_time is not None else None
    )
    tokens_per_second = (
        completion_tokens / elapsed
        if completion_tokens is not None and elapsed > 0
        else None
    )
    logger.info(
        "NVIDIA generation completed for model %s (chunks=%s, duration=%.2fs)",
        model_id,
        content_chunks,
        elapsed,
    )
    yield {
        "type": "metrics",
        "first_token_latency": first_token_latency,
        "total_time": elapsed,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "content_chunks": content_chunks,
        "tokens_per_second": tokens_per_second,
    }
