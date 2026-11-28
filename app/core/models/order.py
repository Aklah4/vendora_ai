import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Session, validates

from app.extensions import db


class Order(db.Model):
    """Amounts are in currency; subtotal is pre-tax/pre-discount merchandise."""

    __tablename__ = "orders"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "customer_id"],
            ["customers.business_id", "customers.id"],
            ondelete="SET NULL (customer_id)",
            name="fk_orders_business_customer",
        ),
        ForeignKeyConstraint(
            ["business_id", "conversation_id"],
            ["conversations.business_id", "conversations.id"],
            ondelete="SET NULL (conversation_id)",
            name="fk_orders_business_conversation",
        ),
        UniqueConstraint("business_id", "id", name="uq_orders_business_id"),
        UniqueConstraint(
            "business_id",
            "order_number",
            name="uq_orders_business_order_number",
        ),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'processing', 'completed', "
            "'cancelled', 'refunded')",
            name="ck_orders_status",
        ),
        CheckConstraint(
            "subtotal >= 0 AND tax_amount >= 0 AND discount_amount >= 0 "
            "AND shipping_amount >= 0 AND additional_charges_amount >= 0 "
            "AND total_amount >= 0",
            name="ck_orders_amounts_nonnegative",
        ),
        CheckConstraint(
            "total_amount = subtotal + tax_amount - discount_amount "
            "+ shipping_amount + additional_charges_amount",
            name="ck_orders_total_consistent",
        ),
        Index("ix_orders_business_status", "business_id", "status"),
        Index("ix_orders_business_customer", "business_id", "customer_id"),
        Index("ix_orders_business_conversation", "business_id", "conversation_id"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    customer_id = db.Column(db.String(36), nullable=True)
    conversation_id = db.Column(db.String(36), nullable=True)
    order_number = db.Column(db.String(50), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")
    subtotal = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    tax_amount = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    discount_amount = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    shipping_amount = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    additional_charges_amount = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    total_amount = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    currency = db.Column(db.String(3), nullable=False)
    notes = db.Column(db.Text, nullable=True)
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

    business = db.relationship("Business", back_populates="orders")
    customer = db.relationship(
        "Customer",
        primaryjoin=(
            "and_(Order.business_id == Customer.business_id, "
            "Order.customer_id == Customer.id)"
        ),
        foreign_keys="[Order.customer_id]",
        back_populates="orders",
    )
    conversation = db.relationship(
        "Conversation",
        primaryjoin=(
            "and_(Order.business_id == Conversation.business_id, "
            "Order.conversation_id == Conversation.id)"
        ),
        foreign_keys="[Order.conversation_id]",
        back_populates="orders",
    )
    items = db.relationship(
        "OrderItem",
        primaryjoin=(
            "and_(Order.business_id == OrderItem.business_id, "
            "Order.id == OrderItem.order_id)"
        ),
        foreign_keys="[OrderItem.order_id]",
        back_populates="order",
        passive_deletes="all",
        order_by="OrderItem.created_at",
    )

    @validates("business")
    def default_currency_from_business(self, key, business):
        if not self.currency:
            self.currency = business.currency or "CAD"
        return business

    @property
    def calculated_total(self):
        amounts = (
            self.subtotal,
            self.tax_amount,
            self.shipping_amount,
            self.additional_charges_amount,
        )
        return sum(
            (amount or Decimal("0.00") for amount in amounts),
            Decimal("0.00"),
        ) - (self.discount_amount or Decimal("0.00"))

    def recalculate_total(self):
        self.total_amount = self.calculated_total

    def __repr__(self):
        return f"<Order {self.order_number!r} business_id={self.business_id!r}>"


class FinancialHistoryDeletionError(RuntimeError):
    """Raised when an application operation attempts to hard-delete history."""


_FINANCIAL_TABLES = frozenset({"orders", "order_items"})


def _is_financial_record(instance):
    table = getattr(type(instance), "__table__", None)
    return table is not None and table.name in _FINANCIAL_TABLES


@event.listens_for(Session, "before_flush")
def prevent_financial_record_deletion(session, flush_context, instances):
    if any(_is_financial_record(instance) for instance in session.deleted):
        raise FinancialHistoryDeletionError(
            "Orders and order items are retained; cancel or refund an order instead."
        )


@event.listens_for(Session, "do_orm_execute")
def prevent_financial_bulk_delete(orm_execute_state):
    if not orm_execute_state.is_delete:
        return
    table = getattr(orm_execute_state.statement, "table", None)
    if table is not None and table.name in _FINANCIAL_TABLES:
        raise FinancialHistoryDeletionError(
            "Orders and order items are retained; cancel or refund an order instead."
        )
