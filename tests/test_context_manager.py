from types import SimpleNamespace

import pytest

from backend.sessions.context_manager import (
    ContextWindowExceeded,
    build_context_plan,
)
from backend.usage.service import estimate_messages_tokens


def make_messages(count, size=200):
    return [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"turn-{index} " + ("x" * size)}
        for index in range(count)
    ]


def test_context_plan_keeps_full_history_when_it_fits():
    model = SimpleNamespace(context_window_tokens=65536, max_output_tokens=8192)
    history = make_messages(8, 100)
    current = {"role": "user", "content": "Continue the conversation."}

    plan = build_context_plan(
        model=model,
        system_messages=[],
        additional_system_messages=[],
        history_messages=history,
        current_user_message=current,
        existing_summary=None,
        summarized_message_count=0,
        requested_output_tokens=2048,
    )

    assert plan.summary_batches == []
    assert plan.history_messages_included == len(history)
    assert plan.history_messages_omitted == 0
    assert plan.messages[-1] == current
    assert plan.messages[:-1] == history


def test_context_plan_slides_old_history_into_summary_batches():
    model = SimpleNamespace(context_window_tokens=65536, max_output_tokens=8192)
    history = make_messages(130, 2000)
    current = {"role": "user", "content": "Please continue from where we stopped."}

    plan = build_context_plan(
        model=model,
        system_messages=[{"role": "system", "content": "Be helpful."}],
        additional_system_messages=[],
        history_messages=history,
        current_user_message=current,
        existing_summary=None,
        summarized_message_count=0,
        requested_output_tokens=2048,
    )

    assert plan.summary_batches
    assert plan.history_messages_omitted > 0
    assert plan.history_messages_included < len(history)
    assert plan.target_summary_message_count == sum(len(batch) for batch in plan.summary_batches)
    assert plan.messages[-1] == current
    assert estimate_messages_tokens(plan.messages) < plan.context_window_tokens


def test_context_plan_reuses_existing_summary_and_only_summarizes_new_old_turns():
    model = SimpleNamespace(context_window_tokens=65536, max_output_tokens=8192)
    history = make_messages(130, 2000)
    current = {"role": "user", "content": "One more question."}

    plan = build_context_plan(
        model=model,
        system_messages=[],
        additional_system_messages=[],
        history_messages=history,
        current_user_message=current,
        existing_summary="The user is building a cloud application.",
        summarized_message_count=20,
        requested_output_tokens=2048,
    )

    assert plan.messages[0]["role"] == "system"
    assert "cloud application" in plan.messages[0]["content"]
    assert plan.target_summary_message_count >= 20
    assert all(batch for batch in plan.summary_batches)


def test_context_plan_rejects_a_single_prompt_larger_than_the_model_budget():
    model = SimpleNamespace(context_window_tokens=4096, max_output_tokens=1024)

    with pytest.raises(ContextWindowExceeded):
        build_context_plan(
            model=model,
            system_messages=[],
            additional_system_messages=[],
            history_messages=[],
            current_user_message={"role": "user", "content": "x" * 30000},
            existing_summary=None,
            summarized_message_count=0,
            requested_output_tokens=1024,
        )


def test_output_budget_is_clamped_to_model_limit():
    model = SimpleNamespace(
        context_window_tokens=65536,
        max_output_tokens=2048,
    )
    plan = build_context_plan(
        model=model,
        system_messages=[],
        additional_system_messages=[],
        history_messages=[],
        current_user_message={"role": "user", "content": "Hello."},
        existing_summary=None,
        summarized_message_count=0,
        requested_output_tokens=8192,
    )

    assert plan.max_output_tokens == 2048


def test_context_summary_redacts_common_credentials_before_sending_to_model():
    from backend.sessions.context_summary import _message_to_text, redact_sensitive_text

    transcript = (
        "API_KEY=nvapi-verysecretvalue password:supersecret "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.signature "
        "AKIAABCDEFGHIJKLMNOP"
    )
    redacted = redact_sensitive_text(transcript)

    assert "verysecretvalue" not in redacted
    assert "supersecret" not in redacted
    assert "payload.signature" not in redacted
    assert "AKIAABCDEFGHIJKLMNOP" not in redacted

    assert _message_to_text({"role": "user", "content": transcript}) == redacted
