
from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)


class SessionCreate(BaseModel):
    title: str = Field(
        default="New Conversation",
        min_length=1,
        max_length=255,
    )

    @model_validator(mode="after")
    def validate_title(self):
        self.title = self.title.strip()

        if not self.title:
            raise ValueError("Conversation title cannot be empty.")

        return self


class SessionUpdate(BaseModel):
    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    is_archived: bool | None = None

    @model_validator(mode="after")
    def validate_updates(self):
        if not self.model_fields_set:
            raise ValueError("At least one update field is required.")

        if "title" in self.model_fields_set:
            if self.title is None:
                raise ValueError("Conversation title cannot be null.")

            self.title = self.title.strip()

            if not self.title:
                raise ValueError("Conversation title cannot be empty.")

        if "is_archived" in self.model_fields_set:
            if self.is_archived is None:
                raise ValueError("Archive status cannot be null.")

        return self


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    role: str
    content: str
    model_id: str | None
    model_name: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    first_token_latency: float | None
    total_time: float | None
    created_at: datetime


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    is_archived: bool
    created_at: datetime
    updated_at: datetime


class SessionDetailResponse(SessionResponse):
    messages: list[MessageResponse]
