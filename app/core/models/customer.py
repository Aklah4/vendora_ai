import uuid
from datetime import datetime, timezone

from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.ext.mutable import MutableDict

from app.extensions import db


class Customer(db.Model):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("business_id", "id", name="uq_customers_business_id"),
        Index("ix_customers_business_email", "business_id", "email"),
        Index("ix_customers_business_phone", "business_id", "phone"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    first_name = db.Column(db.String(100), nullable=True)
    last_name = db.Column(db.String(100), nullable=True)
    email = db.Column(db.String(255), nullable=True)
    phone = db.Column(db.String(30), nullable=True)
    notes = db.Column(db.Text, nullable=True)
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
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    business = db.relationship("Business", back_populates="customers")
    conversations = db.relationship(
        "Conversation",
        primaryjoin=(
            "and_(Customer.business_id == Conversation.business_id, "
            "Customer.id == Conversation.customer_id)"
        ),
        foreign_keys="[Conversation.customer_id]",
        back_populates="customer",
        passive_deletes=True,
    )
    orders = db.relationship(
        "Order",
        primaryjoin=(
            "and_(Customer.business_id == Order.business_id, "
            "Customer.id == Order.customer_id)"
        ),
        foreign_keys="[Order.customer_id]",
        back_populates="customer",
        passive_deletes=True,
    )
    appointments = db.relationship(
        "Appointment",
        primaryjoin=(
            "and_(Customer.business_id == Appointment.business_id, "
            "Customer.id == Appointment.customer_id)"
        ),
        foreign_keys="[Appointment.customer_id]",
        back_populates="customer",
        passive_deletes="all",
    )

    def __repr__(self):
        return f"<Customer {self.id!r} business_id={self.business_id!r}>"
