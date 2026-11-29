import uuid
from datetime import datetime, timezone

from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.ext.mutable import MutableDict

from app.extensions import db


class Agent(db.Model):
    __tablename__ = "agents"
    __table_args__ = (
        UniqueConstraint("business_id", "id", name="uq_agents_business_id"),
        Index("ix_agents_business_active", "business_id", "is_active"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=True)
    system_prompt = db.Column(db.Text, nullable=False)
    personality = db.Column(db.String(100), nullable=False, default="helpful")
    greeting_message = db.Column(
        db.Text,
        nullable=False,
        default="Hello! How can I help you?",
    )
    fallback_message = db.Column(
        db.Text,
        nullable=False,
        default="I could not find an answer to that. Let me connect you with someone.",
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    configuration = db.Column(
        MutableDict.as_mutable(db.JSON),
        nullable=False,
        default=dict,
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    business = db.relationship("Business", back_populates="agents")
    conversations = db.relationship(
        "Conversation",
        primaryjoin=(
            "and_(Agent.business_id == Conversation.business_id, "
            "Agent.id == Conversation.agent_id)"
        ),
        foreign_keys="[Conversation.agent_id]",
        back_populates="agent",
        passive_deletes="all",
    )

    def __repr__(self):
        return f"<Agent {self.name!r} business_id={self.business_id!r}>"
