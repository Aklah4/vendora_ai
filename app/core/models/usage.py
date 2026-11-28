import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlalchemy.ext.mutable import MutableDict

from app.extensions import db


class Usage(db.Model):
    __tablename__ = "usage"
    __table_args__ = (
        UniqueConstraint(
            "business_id",
            "usage_type",
            "unit",
            "period_start",
            "period_end",
            name="uq_usage_business_type_unit_period",
        ),
        UniqueConstraint("business_id", "id", name="uq_usage_business_id"),
        CheckConstraint(
            "usage_type IN ('ai_messages', 'ai_tokens', 'voice_minutes', "
            "'conversations', 'whatsapp_messages', 'instagram_messages')",
            name="ck_usage_type",
        ),
        CheckConstraint("quantity >= 0", name="ck_usage_quantity_nonnegative"),
        CheckConstraint("period_end > period_start", name="ck_usage_period_order"),
        Index(
            "ix_usage_business_type_period",
            "business_id",
            "usage_type",
            "period_start",
            "period_end",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    usage_type = db.Column(db.String(40), nullable=False)
    quantity = db.Column(db.Numeric(20, 6), nullable=False, default=Decimal(0))
    unit = db.Column(db.String(30), nullable=False)
    period_start = db.Column(db.DateTime(timezone=True), nullable=False)
    period_end = db.Column(db.DateTime(timezone=True), nullable=False)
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

    business = db.relationship("Business", back_populates="usage_records")

    def __repr__(self):
        return (
            f"<Usage {self.usage_type!r} quantity={self.quantity} "
            f"business_id={self.business_id!r}>"
        )
