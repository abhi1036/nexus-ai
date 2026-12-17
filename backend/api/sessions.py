
import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from backend.database.connection import get_db
from backend.sessions.models import Conversation, Message
from backend.sessions.schemas import (
    SessionCreate,
    SessionUpdate,
    SessionResponse,
    SessionDetailResponse,
)
from backend.users.dependencies import get_current_user
from backend.users.models import User


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions", tags=["Sessions"])


def database_error(db: Session, operation: str) -> None:
    """Rollback a failed database operation and return a safe error."""

    db.rollback()
    logger.exception("Database error during session operation: %s", operation)

    raise HTTPException(
        status_code=503,
        detail="A database error occurred. Please try again later.",
    )


@router.post("/", response_model=SessionResponse, status_code=201)
def create_session(
    request: SessionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = Conversation(
        title=request.title,
        user_id=current_user.id,
    )

    try:
        db.add(session)
        db.commit()
        db.refresh(session)

        logger.info(
            "Conversation created for user %s.",
            current_user.id,
        )

        return session

    except SQLAlchemyError:
        database_error(db, "create")


@router.get("/", response_model=list[SessionResponse])
def list_sessions(
    include_archived: bool = Query(default=False),
    search: str | None = Query(default=None, max_length=255),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    statement = select(Conversation).where(
        Conversation.user_id == current_user.id
    )

    if not include_archived:
        statement = statement.where(
            Conversation.is_archived.is_(False)
        )

    if search and search.strip():
        search_pattern = f"%{search.strip()}%"

        statement = statement.where(
            or_(
                Conversation.title.ilike(search_pattern),
                Conversation.messages.any(
                    Message.content.ilike(search_pattern)
                ),
            )
        )

    statement = statement.order_by(
        Conversation.updated_at.desc()
    )

    try:
        return db.scalars(statement).all()

    except SQLAlchemyError:
        database_error(db, "list")


@router.get("/{session_id}", response_model=SessionDetailResponse)
def get_session(
    session_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    statement = (
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(
            Conversation.id == session_id,
            Conversation.user_id == current_user.id,
        )
    )

    try:
        session = db.scalar(statement)

        if session is None:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found",
            )

        return session

    except HTTPException:
        raise

    except SQLAlchemyError:
        database_error(db, "retrieve")


@router.patch("/{session_id}", response_model=SessionResponse)
def update_session(
    session_id: UUID,
    request: SessionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    statement = select(Conversation).where(
        Conversation.id == session_id,
        Conversation.user_id == current_user.id,
    )

    try:
        session = db.scalar(statement)

        if session is None:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found",
            )

        updates = request.model_dump(exclude_unset=True)

        if not updates:
            raise HTTPException(
                status_code=400,
                detail="No update fields provided",
            )

        for field, value in updates.items():
            setattr(session, field, value)

        session.updated_at = datetime.now(timezone.utc)

        db.commit()
        db.refresh(session)

        logger.info(
            "Conversation updated for user %s.",
            current_user.id,
        )

        return session

    except HTTPException:
        raise

    except SQLAlchemyError:
        database_error(db, "update")


@router.delete("/{session_id}", status_code=204)
def delete_session(
    session_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    statement = select(Conversation).where(
        Conversation.id == session_id,
        Conversation.user_id == current_user.id,
    )

    try:
        session = db.scalar(statement)

        if session is None:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found",
            )

        db.delete(session)
        db.commit()

        logger.info(
            "Conversation deleted for user %s.",
            current_user.id,
        )

        return Response(status_code=204)

    except HTTPException:
        raise

    except SQLAlchemyError:
        database_error(db, "delete")
