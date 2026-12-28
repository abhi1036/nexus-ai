"""Token-budgeted conversation context planning and sliding-window selection."""

from __future__ import annotations

from dataclasses import dataclass

from backend.usage.service import estimate_messages_tokens

SUMMARY_BATCH_TOKEN_LIMIT = 24_000
MAX_SUMMARY_BATCHES_PER_TURN = 2
CONTEXT_SAFETY_RATIO = 0.05
SUMMARY_RESERVE_RATIO = 0.08


class ContextWindowExceeded(ValueError):
    """Raised when even the current prompt cannot fit the selected model."""


@dataclass
class ContextPlan:
    messages: list[dict]
    recent_messages: list[dict]
    summary_batches: list[list[dict]]
    target_summary_message_count: int
    estimated_input_tokens: int
    reserved_summary_tokens: int
    context_window_tokens: int
    max_output_tokens: int
    history_messages_included: int
    history_messages_omitted: int


def _summary_message(summary: str | None) -> list[dict]:
    if not summary:
        return []
    return [
        {
            "role": "system",
            "content": (
                "CONVERSATION MEMORY (a concise summary of earlier turns):\n"
                f"{summary}\n"
                "Use this as background context. Recent messages take priority "
                "if there is any conflict."
            ),
        }
    ]


def _select_recent_suffix(
    messages: list[dict],
    token_budget: int,
) -> list[dict]:
    selected = []
    used = 0
    for message in reversed(messages):
        cost = estimate_messages_tokens([message])
        if selected and used + cost > token_budget:
            break
        if not selected and cost > token_budget:
            raise ContextWindowExceeded(
                "The latest conversation message is too large for the selected model's context window."
            )
        selected.append(message)
        used += cost
    selected.reverse()
    return selected


def _make_summary_batches(messages: list[dict]) -> list[list[dict]]:
    batches = []
    current = []
    current_tokens = 0

    for message in messages:
        message_tokens = estimate_messages_tokens([message])
        if current and current_tokens + message_tokens > SUMMARY_BATCH_TOKEN_LIMIT:
            batches.append(current)
            if len(batches) >= MAX_SUMMARY_BATCHES_PER_TURN:
                return batches
            current = []
            current_tokens = 0

        current.append(message)
        current_tokens += message_tokens

    if current and len(batches) < MAX_SUMMARY_BATCHES_PER_TURN:
        batches.append(current)

    return batches


def build_context_plan(
    *,
    model,
    system_messages: list[dict],
    additional_system_messages: list[dict],
    history_messages: list[dict],
    current_user_message: dict,
    existing_summary: str | None,
    summarized_message_count: int,
    requested_output_tokens: int,
) -> ContextPlan:
    """Build a bounded context while preserving recent turns and summary memory."""

    context_window = max(4096, int(getattr(model, "context_window_tokens", 65536)))
    max_output = min(
        max(1, int(requested_output_tokens)),
        int(getattr(model, "max_output_tokens", 8192)),
    )
    safety_margin = max(1024, int(context_window * CONTEXT_SAFETY_RATIO))
    input_budget = context_window - max_output - safety_margin

    fixed_messages = (
        list(system_messages)
        + list(additional_system_messages)
        + [current_user_message]
    )
    fixed_tokens = estimate_messages_tokens(fixed_messages)
    if fixed_tokens > input_budget:
        raise ContextWindowExceeded(
            "The current prompt and instructions exceed the selected model's available context. "
            "Shorten the current message or choose a model with a larger context window."
        )

    summary_count = min(max(0, summarized_message_count), len(history_messages))
    remaining_history = history_messages[summary_count:]
    summary_messages = _summary_message(existing_summary)
    summary_tokens = estimate_messages_tokens(summary_messages)

    complete_candidate = fixed_messages[:-1] + summary_messages + remaining_history + [current_user_message]
    candidate_tokens = estimate_messages_tokens(complete_candidate)

    if candidate_tokens <= input_budget:
        return ContextPlan(
            messages=complete_candidate,
            recent_messages=remaining_history,
            summary_batches=[],
            target_summary_message_count=summary_count,
            estimated_input_tokens=candidate_tokens,
            reserved_summary_tokens=0,
            context_window_tokens=context_window,
            max_output_tokens=max_output,
            history_messages_included=len(remaining_history),
            history_messages_omitted=0,
        )

    reserve_for_new_summary = max(512, int(input_budget * SUMMARY_RESERVE_RATIO))
    recent_budget = input_budget - fixed_tokens - summary_tokens - reserve_for_new_summary
    if recent_budget < 1:
        raise ContextWindowExceeded(
            "The selected model's context is too small for the current prompt and conversation memory."
        )

    recent = _select_recent_suffix(remaining_history, recent_budget)
    omitted_count = len(remaining_history) - len(recent)
    to_summarize = remaining_history[:omitted_count]
    batches = _make_summary_batches(to_summarize)

    processed_count = sum(len(batch) for batch in batches)
    target_count = summary_count + processed_count
    estimated_summary_input = sum(
        estimate_messages_tokens(batch) + estimate_messages_tokens([
            {
                "role": "system",
                "content": "Summarize older conversation history into concise memory.",
            }
        ])
        for batch in batches
    )
    reserved_summary_tokens = estimated_summary_input + (1024 * len(batches))

    planned_messages = (
        list(system_messages)
        + list(additional_system_messages)
        + summary_messages
        + recent
        + [current_user_message]
    )
    estimated_input_tokens = estimate_messages_tokens(planned_messages)

    if estimated_input_tokens > input_budget:
        raise ContextWindowExceeded(
            "The current prompt does not fit the selected model's context budget."
        )

    return ContextPlan(
        messages=planned_messages,
        recent_messages=recent,
        summary_batches=batches,
        target_summary_message_count=target_count,
        estimated_input_tokens=estimated_input_tokens,
        reserved_summary_tokens=reserved_summary_tokens,
        context_window_tokens=context_window,
        max_output_tokens=max_output,
        history_messages_included=len(recent),
        history_messages_omitted=omitted_count,
    )


def build_final_context(
    *,
    system_messages: list[dict],
    additional_system_messages: list[dict],
    summary: str | None,
    recent_messages: list[dict],
    current_user_message: dict,
) -> list[dict]:
    return (
        list(system_messages)
        + list(additional_system_messages)
        + _summary_message(summary)
        + list(recent_messages)
        + [current_user_message]
    )
