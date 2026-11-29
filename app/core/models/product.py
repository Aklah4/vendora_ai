import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlalchemy.orm import validates

from app.extensions import db


class Product(db.Model):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("business_id", "id", name="uq_products_business_id"),
        UniqueConstraint("business_id", "slug", name="uq_products_business_slug"),
        UniqueConstraint("business_id", "sku", name="uq_products_business_sku"),
        CheckConstraint("price >= 0", name="ck_products_price_nonnegative"),
        Index("ix_products_business_active", "business_id", "is_active"),
        Index("ix_products_business_name", "business_id", "name"),
        Index("ix_products_business_category", "business_id", "category"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = db.Column(db.String(150), nullable=False)
    slug = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text, nullable=True)
    price = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    sku = db.Column(db.String(100), nullable=True)
    category = db.Column(db.String(100), nullable=True)
    image_url = db.Column(db.String(2048), nullable=True)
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

    business = db.relationship("Business", back_populates="products")
    variants = db.relationship(
        "ProductVariant",
        primaryjoin=(
            "and_(Product.business_id == ProductVariant.business_id, "
            "Product.id == ProductVariant.product_id)"
        ),
        foreign_keys="[ProductVariant.business_id, ProductVariant.product_id]",
        back_populates="product",
        cascade="all, delete-orphan",
    )
    order_items = db.relationship(
        "OrderItem",
        primaryjoin=(
            "and_(Product.business_id == OrderItem.business_id, "
            "Product.id == OrderItem.product_id)"
        ),
        foreign_keys="[OrderItem.product_id]",
        back_populates="product",
        passive_deletes="all",
    )

    @validates("business")
    def default_currency_from_business(self, key, business):
        if not self.currency:
            self.currency = business.currency or "CAD"
        return business

    def __repr__(self):
        return f"<Product {self.name!r} business_id={self.business_id!r}>"
