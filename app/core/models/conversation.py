import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint

from app.extensions import db


class Conversation(db.Model):
    __tablename__ = "conversations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "customer_id"],
            ["customers.business_id", "customers.id"],
            ondelete="SET NULL (customer_id)",
            name="fk_conversations_business_customer",
        ),
        ForeignKeyConstraint(
            ["business_id", "agent_id"],
            ["agents.business_id", "agents.id"],
            ondelete="RESTRICT",
            name="fk_conversations_business_agent",
        ),
        ForeignKeyConstraint(
            ["business_id", "assigned_user_id"],
            ["users.business_id", "users.id"],
            ondelete="SET NULL (assigned_user_id)",
            name="fk_conversations_business_assigned_user",
        ),
        UniqueConstraint("business_id", "id", name="uq_conversations_business_id"),
        UniqueConstraint(
            "business_id",
            "session_token",
            name="uq_conversations_business_session_token",
        ),
        CheckConstraint(
            "channel IN ('web', 'whatsapp', 'instagram', 'voice')",
            name="ck_conversations_channel",
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="ck_conversations_end_after_start",
        ),
        Index("ix_conversations_business_status", "business_id", "status"),
        Index("ix_conversations_business_customer", "business_id", "customer_id"),
        Index("ix_conversations_business_agent", "business_id", "agent_id"),
        Index(
            "ix_conversations_business_assigned_user", "business_id", "assigned_user_id"
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    customer_id = db.Column(db.String(36), nullable=True)
    agent_id = db.Column(db.String(36), nullable=False)
    channel = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="active")
    session_token = db.Column(db.String(128), nullable=False)
    assigned_user_id = db.Column(db.String(36), nullable=True)
    human_handoff = db.Column(db.Boolean, nullable=False, default=False)
    started_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    ended_at = db.Column(db.DateTime(timezone=True), nullable=True)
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

    business = db.relationship("Business", back_populates="conversations")
    customer = db.relationship(
        "Customer",
        primaryjoin=(
            "and_(Conversation.business_id == Customer.business_id, "
            "Conversation.customer_id == Customer.id)"
        ),
        foreign_keys="[Conversation.customer_id]",
        back_populates="conversations",
    )
    agent = db.relationship(
        "Agent",
        primaryjoin=(
            "and_(Conversation.business_id == Agent.business_id, "
            "Conversation.agent_id == Agent.id)"
        ),
        foreign_keys="[Conversation.agent_id]",
        back_populates="conversations",
    )
    assigned_user = db.relationship(
        "User",
        primaryjoin=(
            "and_(Conversation.business_id == User.business_id, "
            "Conversation.assigned_user_id == User.id)"
        ),
        foreign_keys="[Conversation.assigned_user_id]",
        back_populates="assigned_conversations",
    )
    messages = db.relationship(
        "Message",
        primaryjoin=(
            "and_(Conversation.business_id == Message.business_id, "
            "Conversation.id == Message.conversation_id)"
        ),
        foreign_keys="[Message.conversation_id]",
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Message.created_at",
    )
    orders = db.relationship(
        "Order",
        primaryjoin=(
            "and_(Conversation.business_id == Order.business_id, "
            "Conversation.id == Order.conversation_id)"
        ),
        foreign_keys="[Order.conversation_id]",
        back_populates="conversation",
        passive_deletes=True,
    )
    appointments = db.relationship(
        "Appointment",
        primaryjoin=(
            "and_(Conversation.business_id == Appointment.business_id, "
            "Conversation.id == Appointment.conversation_id)"
        ),
        foreign_keys="[Appointment.conversation_id]",
        back_populates="conversation",
        passive_deletes="all",
    )

    def __repr__(self):
        return f"<Conversation {self.id!r} channel={self.channel!r}>"
