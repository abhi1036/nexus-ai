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

        previous_messages = [
            {"role": message.role, "content": restore_content(message.content)}
            for message in conversation.messages
            if message.role in ("user", "assistant")
        ]
        messages_for_model = system_messages + previous_messages + [
            {"role": "user", "content": user_message["content"]}
        ]
    else:
        messages_for_model = request.messages

    web_search_result = None
    search_query = extract_search_text(user_message["content"])
    if should_search_web(search_query):
        web_search_result = search_web(search_query)
        messages_for_model.insert(
            len(system_messages),
            {
                "role": "system",
                "content": build_search_context(web_search_result),
            },
        )

    try:
        routing = route_request(messages=messages_for_model, model_override=request.model)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    if request.session_id is not None:
        try:
            db.add(
                Message(
                    conversation_id=conversation.id,
                    role="user",
                    content=serialize_content(user_message["content"]),
                )
            )
            conversation.updated_at = datetime.now(timezone.utc)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception(
                "Failed to save user message. User=%s, session=%s",
                owner_id,
                request.session_id,
            )
            raise HTTPException(
                status_code=503,
                detail="Unable to save your message. Please try again.",
            ) from exc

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

        try:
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
                max_tokens=request.max_tokens,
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

            if session_id is not None and not generation_failed and assistant_content:
                stream_db = None
                try:
                    stream_db = session_factory()
                    conversation_record = stream_db.scalar(
                        select(Conversation).where(
                            Conversation.id == session_id,
                            Conversation.user_id == owner_id,
                        )
                    )
                    if conversation_record is not None:
                        metrics = final_metrics or {}
                        assistant_message = Message(
                            conversation_id=conversation_record.id,
                            role="assistant",
                            content="".join(assistant_content),
                            model_id=metrics.get("model_id"),
                            model_name=metrics.get("model_name"),
                            prompt_tokens=metrics.get("prompt_tokens"),
                            completion_tokens=metrics.get("completion_tokens"),
                            first_token_latency=metrics.get("first_token_latency"),
                            total_time=metrics.get("total_time"),
                        )
                        stream_db.add(assistant_message)
                        conversation_record.updated_at = datetime.now(timezone.utc)
                        stream_db.commit()
                        logger.info(
                            "Assistant response saved. User=%s, session=%s",
                            owner_id,
                            session_id,
                        )
                except Exception:
                    if stream_db is not None:
                        stream_db.rollback()
                    logger.exception(
                        "Failed to persist assistant response. User=%s, session=%s",
                        owner_id,
                        session_id,
                    )
                    yield "data: " + json.dumps({
                        "type": "error",
                        "message": "Response generated, but could not be saved to conversation history.",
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
                    logger.exception("Failed to close chat event iterator. User=%s", owner_id)
            logger.info("Chat stream finished. User=%s, session=%s", owner_id, session_id)

        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
