import logging
import os
import time
from typing import Iterator

from pathlib import Path

from backend.core.environment import load_app_environment
from openai import OpenAI

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_app_environment(PROJECT_ROOT / ".env")

api_key = os.getenv("NVIDIA_API_KEY")
if not api_key:
    raise RuntimeError("NVIDIA_API_KEY is not configured.")

client = OpenAI(
    base_url=os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
    api_key=api_key,
    # Keep stalled provider calls bounded. The model executor can try an
    # eligible fallback when a request fails before any content is streamed.
    timeout=90.0,
    max_retries=0,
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

    is_minimax = model_id == "minimaxai/minimax-m3.1-flash"
    # MiniMax has recently been overloaded. Allow 8 seconds for each upstream
    # read to begin/respond; the executor will promptly try the configured
    # fallback when no content has started. Other models retain the shared
    # provider timeout.
    request_client = client.with_options(timeout=8.0) if is_minimax else client

    request_options = {
        "model": model_id,
        "messages": messages,
        "temperature": 1.0 if is_minimax else temperature,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }

    if is_minimax:
        # Match NVIDIA's published MiniMax M3.1 Flash sampling settings.
        request_options["top_p"] = 0.95
        if enable_thinking:
            request_options["extra_body"] = {
                "chat_template_kwargs": {"thinking_mode": "enabled"}
            }
        logger.info(
            "Using MiniMax M3.1 Flash settings (temperature=1.0, top_p=0.95, read_timeout=8s)"
        )
    else:
        request_options["extra_body"] = {
            "chat_template_kwargs": {"enable_thinking": enable_thinking}
        }

    logger.info("Starting NVIDIA generation for model %s", model_id)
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
