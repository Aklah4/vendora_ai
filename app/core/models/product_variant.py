import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.ext.mutable import MutableDict

from app.extensions import db


class ProductVariant(db.Model):
    __tablename__ = "product_variants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "product_id"],
            ["products.business_id", "products.id"],
            ondelete="RESTRICT",
            name="fk_product_variants_business_product",
        ),
        UniqueConstraint("business_id", "id", name="uq_product_variants_business_id"),
        UniqueConstraint(
            "business_id",
            "product_id",
            "id",
            name="uq_product_variants_business_product_id",
        ),
        UniqueConstraint(
            "business_id",
            "product_id",
            "name",
            name="uq_product_variants_business_product_name",
        ),
        UniqueConstraint("business_id", "sku", name="uq_product_variants_business_sku"),
        CheckConstraint(
            "price_override IS NULL OR price_override >= 0",
            name="ck_product_variants_price_override_nonnegative",
        ),
        CheckConstraint(
            "stock_quantity >= 0",
            name="ck_product_variants_stock_nonnegative",
        ),
        Index(
            "ix_product_variants_product_active",
            "business_id",
            "product_id",
            "is_active",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    product_id = db.Column(db.String(36), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    sku = db.Column(db.String(100), nullable=True)
    price_override = db.Column(db.Numeric(12, 2), nullable=True)
    stock_quantity = db.Column(db.Integer, nullable=False, default=0)
    attributes = db.Column(
        MutableDict.as_mutable(db.JSON),
        nullable=False,
        default=dict,
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)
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

    product = db.relationship(
        "Product",
        primaryjoin=(
            "and_(ProductVariant.business_id == Product.business_id, "
            "ProductVariant.product_id == Product.id)"
        ),
        foreign_keys="[ProductVariant.business_id, ProductVariant.product_id]",
        back_populates="variants",
    )
    order_items = db.relationship(
        "OrderItem",
        primaryjoin=(
            "and_(ProductVariant.business_id == OrderItem.business_id, "
            "ProductVariant.product_id == OrderItem.product_id, "
            "ProductVariant.id == OrderItem.product_variant_id)"
        ),
        foreign_keys="[OrderItem.product_variant_id]",
        back_populates="product_variant",
        passive_deletes="all",
    )

    def __repr__(self):
        return f"<ProductVariant {self.name!r} product_id={self.product_id!r}>"
