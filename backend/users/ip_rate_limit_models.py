
import uuid

from datetime import datetime, timezone

from sqlalchemy import DateTime, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class IPRateLimitAttempt(Base):
    __tablename__ = "ip_rate_limit_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    ip_address: Mapped[str] = mapped_column(
        String(45),
        nullable=False,
        index=True
    )

    endpoint: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True
    )

    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True
    )
