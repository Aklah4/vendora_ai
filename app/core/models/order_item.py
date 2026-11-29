import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.orm import validates

from app.extensions import db


class OrderItem(db.Model):
    __tablename__ = "order_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "order_id"],
            ["orders.business_id", "orders.id"],
            ondelete="RESTRICT",
            name="fk_order_items_business_order",
        ),
        ForeignKeyConstraint(
            ["business_id", "product_id"],
            ["products.business_id", "products.id"],
            ondelete="SET NULL (product_id)",
            name="fk_order_items_business_product",
        ),
        ForeignKeyConstraint(
            ["business_id", "product_id", "product_variant_id"],
            [
                "product_variants.business_id",
                "product_variants.product_id",
                "product_variants.id",
            ],
            ondelete="SET NULL (product_variant_id)",
            name="fk_order_items_business_product_variant",
        ),
        UniqueConstraint("business_id", "id", name="uq_order_items_business_id"),
        CheckConstraint("quantity > 0", name="ck_order_items_quantity_positive"),
        CheckConstraint(
            "unit_price >= 0 AND subtotal >= 0",
            name="ck_order_items_amounts_nonnegative",
        ),
        CheckConstraint(
            "subtotal = unit_price * quantity",
            name="ck_order_items_subtotal_consistent",
        ),
        CheckConstraint(
            "product_variant_id IS NULL OR product_id IS NOT NULL",
            name="ck_order_items_variant_requires_product",
        ),
        Index("ix_order_items_business_order", "business_id", "order_id"),
        Index(
            "ix_order_items_business_product_variant",
            "business_id",
            "product_id",
            "product_variant_id",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    order_id = db.Column(db.String(36), nullable=False)
    product_id = db.Column(db.String(36), nullable=True)
    product_variant_id = db.Column(db.String(36), nullable=True)
    product_name = db.Column(db.String(150), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Numeric(12, 2), nullable=False)
    subtotal = db.Column(db.Numeric(12, 2), nullable=False)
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

    order = db.relationship(
        "Order",
        primaryjoin=(
            "and_(OrderItem.business_id == Order.business_id, "
            "OrderItem.order_id == Order.id)"
        ),
        foreign_keys="[OrderItem.order_id]",
        back_populates="items",
    )
    product = db.relationship(
        "Product",
        primaryjoin=(
            "and_(OrderItem.business_id == Product.business_id, "
            "OrderItem.product_id == Product.id)"
        ),
        foreign_keys="[OrderItem.product_id]",
        back_populates="order_items",
    )
    product_variant = db.relationship(
        "ProductVariant",
        primaryjoin=(
            "and_(OrderItem.business_id == ProductVariant.business_id, "
            "OrderItem.product_id == ProductVariant.product_id, "
            "OrderItem.product_variant_id == ProductVariant.id)"
        ),
        foreign_keys="[OrderItem.product_variant_id]",
        back_populates="order_items",
    )

    @validates("order", "product")
    def validate_currency_consistency(self, key, related):
        order = related if key == "order" else self.order
        product = related if key == "product" else self.product
        if (
            order is not None
            and product is not None
            and order.currency != product.currency
        ):
            raise ValueError("Order item and product currencies must match.")
        return related

    @property
    def currency(self):
        return self.order.currency if self.order is not None else None

    def __repr__(self):
        return f"<OrderItem {self.product_name!r} quantity={self.quantity}>"
