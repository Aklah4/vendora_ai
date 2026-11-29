import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.ext.mutable import MutableDict

from app.extensions import db


class Message(db.Model):
    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "conversation_id"],
            ["conversations.business_id", "conversations.id"],
            ondelete="CASCADE",
            name="fk_messages_business_conversation",
        ),
        UniqueConstraint("business_id", "id", name="uq_messages_business_id"),
        CheckConstraint(
            "sender_type IN ('customer', 'assistant', 'user', 'system', 'tool')",
            name="ck_messages_sender_type",
        ),
        Index(
            "ix_messages_business_conversation_created",
            "business_id",
            "conversation_id",
            "created_at",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    conversation_id = db.Column(db.String(36), nullable=False)
    sender_type = db.Column(db.String(20), nullable=False)
    content = db.Column(db.Text, nullable=False)
    content_type = db.Column(db.String(30), nullable=False, default="text")
    metadata_json = db.Column(
        "metadata",
        MutableDict.as_mutable(db.JSON),
        nullable=False,
        default=dict,
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    conversation = db.relationship(
        "Conversation",
        primaryjoin=(
            "and_(Message.business_id == Conversation.business_id, "
            "Message.conversation_id == Conversation.id)"
        ),
        foreign_keys="[Message.conversation_id]",
        back_populates="messages",
    )

    def __repr__(self):
        return f"<Message {self.id!r} conversation_id={self.conversation_id!r}>"
