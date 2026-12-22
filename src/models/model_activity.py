from datetime import datetime

from sqlalchemy import DateTime, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.models.model_base import Base


class Activity(Base):
    """Keep identifiers even when an account or membership is removed."""

    __tablename__ = "activity"
    __table_args__ = (
        Index("ix_activity_team_task", "team_id", "task_id", "id"),
        Index("ix_activity_inbox", "team_id", "recipient_id", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int]
    author_id: Mapped[int]
    task_id: Mapped[int | None]
    recipient_id: Mapped[int | None]
    action: Mapped[str] = mapped_column(String(50))
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PostReceipt(Base):
    """Deduplication marker. No request bodies or authentication secrets."""

    __tablename__ = "post_receipts"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
