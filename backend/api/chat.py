import json
import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.database.connection import get_db, get_session_factory
from backend.sessions.models import Conversation, Message
from backend.router.router import route_request
from backend.router.executor import execute_with_fallback
from backend.users.dependencies import get_current_user
from backend.users.models import User

from sqlalchemy.exc import SQLAlchemyError

from backend.users.chat_rate_limit_service import check_chat_rate_limit
from backend.web.search import (
    build_search_context,
    extract_search_text,
    search_web,
    should_search_web,
)
from backend.sessions.context_manager import (
    ContextWindowExceeded,
    build_context_plan,
    build_final_context,
)
from backend.sessions.context_summary import summarize_history
from backend.usage.service import (
    estimate_messages_tokens,
    estimate_text_tokens,
    record_usage,
    release_usage_reservation,
    reserve_user_usage,
    resize_usage_reservation,
)
from backend.models.registry import get_model

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Chat"])

ALLOWED_MESSAGE_ROLES = {"system", "developer", "user", "assistant", "tool"}
MAX_CHAT_MESSAGES = 100
MAX_CHAT_CONTENT_BYTES = 4 * 1024 * 1024


class ChatRequest(BaseModel):
    messages: list[dict] = Field(min_length=1, max_length=MAX_CHAT_MESSAGES)
    session_id: UUID | None = None
    model: str | None = None
    temperature: float = Field(default=0.6, ge=0, le=2)
    max_tokens: int = Field(default=2048, gt=0, le=8192)
    enable_thinking: bool = False

    @field_validator("messages")
    @classmethod
    def validate_messages(cls, messages):
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                raise ValueError(f"Message at index {index} must be an object.")
            role = message.get("role")
            if role not in ALLOWED_MESSAGE_ROLES:
                raise ValueError(f"Message at index {index} has an invalid role.")
            if "content" not in message:
                raise ValueError(f"Message at index {index} is missing content.")
            if role == "user" and message["content"] is None:
                raise ValueError(f"User message at index {index} cannot have null content.")

        try:
            serialized = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
            content_size = len(serialized.encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Messages must contain valid JSON-compatible content.") from exc

        if content_size > MAX_CHAT_CONTENT_BYTES:
            raise ValueError(
                f"Chat message content exceeds the {MAX_CHAT_CONTENT_BYTES // (1024 * 1024)} MiB request limit."
            )
        return messages


def restore_content(content: str):
    """Restore serialized multimodal content when possible."""
    try:
        restored = json.loads(content)
        if isinstance(restored, (list, dict)):
            return restored
    except (json.JSONDecodeError, TypeError):
        pass
    return content


def serialize_content(content):
    """Store text directly and structured content as JSON."""
    if isinstance(content, str):
        return content
    return json.dumps(content)


@router.post("/chat")
def chat(
    request: ChatRequest,
    db: Session = Depends(get_db),
    session_factory=Depends(get_session_factory),
    current_user: User = Depends(get_current_user),
):
    # Capture the scalar identity before any commit. SQLAlchemy expires ORM
    # attributes on commit, so reading current_user.id later can issue an
    # implicit SELECT and hold a pooled connection during the SSE response.
    owner_id = current_user.id

    logger.info(
        "Chat request received. User=%s, session=%s",
        owner_id,
        request.session_id,
    )

    user_message = next(
        (message for message in reversed(request.messages) if message.get("role") == "user"),
        None,
    )
    if user_message is None:
        raise HTTPException(status_code=400, detail="At least one user message is required.")
        # Enforce per-user chat quotas before routing or calling a model.
    try:
        allowed, retry_after = check_chat_rate_limit(
            db,
            owner_id,
        )

        # Persist accepted attempts even if model generation later fails.
        if allowed:
            db.commit()
        else:
            db.rollback()

    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception(
            "Chat rate-limit check failed. User=%s",
            owner_id,
        )
        raise HTTPException(
            status_code=503,
            detail="Chat service is temporarily unavailable. Please try again.",
        ) from exc

    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Chat request limit exceeded. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    system_messages = [
        message for message in request.messages
        if message.get("role") in ("system", "developer")
    ]
    current_user_message = {
        "role": "user",
        "content": user_message["content"],
    }

    conversation = None
    history_messages = []
    existing_summary = None
    summarized_message_count = 0

    if request.session_id is not None:
        conversation = db.scalar(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(
                Conversation.id == request.session_id,
                Conversation.user_id == owner_id,
            )
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")

        history_messages = [
            {"role": message.role, "content": restore_content(message.content)}
            for message in conversation.messages
            if message.role in ("user", "assistant")
        ]
        existing_summary = conversation.context_summary
        summarized_message_count = conversation.summary_message_count or 0

    web_search_result = None
    additional_system_messages = []
    search_query = extract_search_text(user_message["content"])
    if should_search_web(search_query):
        web_search_result = search_web(search_query)
        additional_system_messages.append({
            "role": "system",
            "content": build_search_context(web_search_result),
        })

    routing_messages = system_messages + additional_system_messages + [current_user_message]
    try:
        routing = route_request(messages=routing_messages, model_override=request.model)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    try:
        context_plan = build_context_plan(
            model=routing["model"],
            system_messages=system_messages,
            additional_system_messages=additional_system_messages,
            history_messages=history_messages,
            current_user_message=current_user_message,
            existing_summary=existing_summary,
            summarized_message_count=summarized_message_count,
            requested_output_tokens=request.max_tokens,
        )
    except ContextWindowExceeded as error:
        raise HTTPException(status_code=413, detail=str(error)) from error

    reservation_tokens = int(
        (
            context_plan.estimated_input_tokens
            + context_plan.max_output_tokens
            + context_plan.reserved_summary_tokens
        ) * 1.15
    )
    reservation, quota_retry_after = reserve_user_usage(
        db,
        owner_id,
        reservation_tokens,
    )
    if reservation is None:
        db.rollback()
        raise HTTPException(
            status_code=429,
            detail="Your rolling 24-hour token budget has been reached. Please try again later.",
            headers={"Retry-After": str(quota_retry_after)},
        )
    reservation_id = reservation.id
    db.commit()

    rolling_summary = existing_summary
    rolling_summary_count = summarized_message_count
    summary_model = get_model("lightning")

    try:
        for batch in context_plan.summary_batches:
            try:
                rolling_summary, summary_input_tokens, summary_output_tokens = summarize_history(
                    rolling_summary,
                    batch,
                )
                rolling_summary_count += len(batch)
                record_usage(
                    db,
                    user_id=owner_id,
                    conversation_id=request.session_id,
                    model_id=summary_model.id,
                    model_name=summary_model.name,
                    prompt_tokens=summary_input_tokens,
                    completion_tokens=summary_output_tokens,
                    usage_type="summary",
                )
                db.commit()
            except Exception as error:
                db.rollback()
                logger.exception(
                    "Conversation summarization failed. User=%s, session=%s",
                    owner_id,
                    request.session_id,
                )
                raise HTTPException(
                    status_code=503,
                    detail=(
                        "Nexus AI could not safely summarize this long conversation. "
                        "Please retry; the older conversation history has not been discarded."
                    ),
                ) from error

        recent_messages = list(context_plan.recent_messages)
        messages_for_model = build_final_context(
            system_messages=system_messages,
            additional_system_messages=additional_system_messages,
            summary=rolling_summary,
            recent_messages=recent_messages,
            current_user_message=current_user_message,
        )
        actual_input_estimate = estimate_messages_tokens(messages_for_model)
        safe_input_limit = (
            context_plan.context_window_tokens
            - context_plan.max_output_tokens
            - max(1024, int(context_plan.context_window_tokens * 0.05))
        )

        while actual_input_estimate > safe_input_limit and recent_messages:
            recent_messages.pop(0)
            messages_for_model = build_final_context(
                system_messages=system_messages,
                additional_system_messages=additional_system_messages,
                summary=rolling_summary,
                recent_messages=recent_messages,
                current_user_message=current_user_message,
            )
            actual_input_estimate = estimate_messages_tokens(messages_for_model)

        if actual_input_estimate > safe_input_limit:
            raise ContextWindowExceeded(
                "The prepared conversation still exceeds the selected model's context budget."
            )

        # Summary calls have already been recorded. Keep only the remaining
        # main-generation reservation so completed summary usage is not
        # double-counted while concurrent requests are checked.
        resize_usage_reservation(
            db,
            reservation_id,
            int((actual_input_estimate + context_plan.max_output_tokens) * 1.15),
        )

        if conversation is not None and (
            rolling_summary != existing_summary
            or rolling_summary_count != summarized_message_count
        ):
            conversation.context_summary = rolling_summary
            conversation.summary_message_count = rolling_summary_count
            conversation.summary_updated_at = datetime.now(timezone.utc)

        if request.session_id is not None:
            db.add(
                Message(
                    conversation_id=conversation.id,
                    role="user",
                    content=serialize_content(user_message["content"]),
                )
            )
            conversation.updated_at = datetime.now(timezone.utc)

        db.commit()
    except ContextWindowExceeded as error:
        db.rollback()
        release_usage_reservation(db, reservation_id)
        db.commit()
        raise HTTPException(status_code=413, detail=str(error)) from error
    except Exception:
        db.rollback()
        release_usage_reservation(db, reservation_id)
        db.commit()
        raise

    session_id = request.session_id

    # Generation runs after this endpoint returns. Release the request-scoped
    # database session before streaming so long model calls do not reserve a
    # connection from the small production pool. Persistence uses stream_db.
    db.close()

    def event_stream():
        logger.info(
            "Chat stream started. User=%s, session=%s, model=%s",
            owner_id,
            session_id,
            routing["model"].id,
        )
        assistant_content = []
        final_metrics = None
        generation_failed = False
        events = None
        usage_recorded = False

        try:
            yield "data: " + json.dumps({
                "type": "context",
                "estimated_input_tokens": actual_input_estimate,
                "context_window_tokens": context_plan.context_window_tokens,
                "max_output_tokens": context_plan.max_output_tokens,
                "summary_used": bool(rolling_summary),
                "history_messages_included": len(recent_messages),
                "history_messages_omitted": context_plan.history_messages_omitted,
            }) + "\n\n"

            if web_search_result is not None:
                source_metadata = [
                    {
                        "title": source["title"],
                        "url": source["url"],
                        "published_date": source.get("published_date"),
                    }
                    for source in web_search_result.get("sources", [])
                ]
                yield "data: " + json.dumps({
                    "type": "web_search",
                    "status": web_search_result["status"],
                    "query": web_search_result["query"],
                    "searched_at": web_search_result["searched_at"],
                    "sources": source_metadata,
                }) + "\n\n"

            events = execute_with_fallback(
                primary_model=routing["model"],
                messages=messages_for_model,
                temperature=request.temperature,
                max_tokens=context_plan.max_output_tokens,
                enable_thinking=request.enable_thinking,
            )
            for event in events:
                event_type = event["type"]
                if event_type == "content":
                    assistant_content.append(event["content"])
                elif event_type == "metrics":
                    final_metrics = event
                elif event_type == "error":
                    generation_failed = True
                logger.debug(
                    "Sending chat event. User=%s, event_type=%s",
                    owner_id,
                    event_type,
                )
                yield f"data: {json.dumps(event)}\n\n"

            stream_db = None
            try:
                stream_db = session_factory()
                metrics = final_metrics or {}
                used_model_id = metrics.get("model_id") or routing["model"].id
                used_model_name = metrics.get("model_name") or routing["model"].name
                prompt_tokens = int(
                    metrics.get("prompt_tokens")
                    or actual_input_estimate
                )
                completion_tokens = int(
                    metrics.get("completion_tokens")
                    or estimate_text_tokens("".join(assistant_content))
                )

                if session_id is not None and not generation_failed and assistant_content:
                    conversation_record = stream_db.scalar(
                        select(Conversation).where(
                            Conversation.id == session_id,
                            Conversation.user_id == owner_id,
                        )
                    )
                    if conversation_record is not None:
                        assistant_message = Message(
                            conversation_id=conversation_record.id,
                            role="assistant",
                            content="".join(assistant_content),
                            model_id=used_model_id,
                            model_name=used_model_name,
                            prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens,
                            first_token_latency=metrics.get("first_token_latency"),
                            total_time=metrics.get("total_time"),
                        )
                        stream_db.add(assistant_message)
                        conversation_record.updated_at = datetime.now(timezone.utc)
                        # Persist the conversation before adding usage rows so
                        # message persistence failures remain isolated and
                        # usage accounting can still be finalized separately.
                        stream_db.commit()

                record_usage(
                    stream_db,
                    user_id=owner_id,
                    conversation_id=session_id,
                    model_id=used_model_id,
                    model_name=used_model_name,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    usage_type="chat",
                )
                release_usage_reservation(stream_db, reservation_id)
                stream_db.commit()
                usage_recorded = True

                if session_id is not None and not generation_failed and assistant_content:
                    logger.info(
                        "Assistant response saved. User=%s, session=%s",
                        owner_id,
                        session_id,
                    )
            except Exception:
                if stream_db is not None:
                    stream_db.rollback()
                logger.exception(
                    "Failed to persist response or usage. User=%s, session=%s",
                    owner_id,
                    session_id,
                )
                yield "data: " + json.dumps({
                    "type": "error",
                    "message": "Response generated, but could not be saved to conversation history or usage totals.",
                    "error": "Message persistence failed.",
                }) + "\n\n"
            finally:
                if stream_db is not None:
                    stream_db.close()

        except GeneratorExit:
            logger.info("Chat client disconnected. User=%s, session=%s", owner_id, session_id)
            raise
        except Exception:
            logger.exception(
                "Unexpected chat streaming failure. User=%s, session=%s",
                owner_id,
                session_id,
            )
            yield "data: " + json.dumps({
                "type": "error",
                "message": "An unexpected error occurred. Please try again.",
                "error": "Internal chat processing error.",
            }) + "\n\n"
        finally:
            close = getattr(events, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.exception("Failed to close chat event iterator for user %s", owner_id)

            # A disconnect or an unexpected streaming exception must not leave
            # an active quota reservation behind indefinitely.
            if not usage_recorded:
                fallback_db = None
                try:
                    fallback_db = session_factory()
                    metrics = final_metrics or {}
                    record_usage(
                        fallback_db,
                        user_id=owner_id,
                        conversation_id=session_id,
                        model_id=metrics.get("model_id") or routing["model"].id,
                        model_name=metrics.get("model_name") or routing["model"].name,
                        prompt_tokens=int(metrics.get("prompt_tokens") or actual_input_estimate),
                        completion_tokens=int(
                            metrics.get("completion_tokens")
                            or estimate_text_tokens("".join(assistant_content))
                        ),
                        usage_type="chat",
                    )
                    release_usage_reservation(fallback_db, reservation_id)
                    fallback_db.commit()
                    usage_recorded = True
                except Exception:
                    if fallback_db is not None:
                        fallback_db.rollback()
                    logger.exception(
                        "Failed to finalize usage reservation. User=%s, session=%s",
                        owner_id,
                        session_id,
                    )
                finally:
                    if fallback_db is not None:
                        fallback_db.close()

            logger.info("Chat stream finished. User=%s, session=%s", owner_id, session_id)

        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
