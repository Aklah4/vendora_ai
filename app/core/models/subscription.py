import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint, text

from app.extensions import db


class Subscription(db.Model):
    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("business_id", "id", name="uq_subscriptions_business_id"),
        UniqueConstraint(
            "billing_provider",
            "provider_subscription_id",
            name="uq_subscriptions_provider_subscription",
        ),
        CheckConstraint(
            "billing_provider IN ('stripe', 'paystack')",
            name="ck_subscriptions_billing_provider",
        ),
        CheckConstraint(
            "status IN ('trialing', 'active', 'past_due', 'canceled', "
            "'unpaid', 'incomplete', 'incomplete_expired', 'paused')",
            name="ck_subscriptions_status",
        ),
        CheckConstraint(
            "billing_interval IN ('monthly', 'yearly')",
            name="ck_subscriptions_billing_interval",
        ),
        CheckConstraint(
            "current_period_end IS NULL OR current_period_start IS NULL "
            "OR current_period_end > current_period_start",
            name="ck_subscriptions_period_order",
        ),
        Index(
            "uq_subscriptions_one_current_per_business",
            "business_id",
            unique=True,
            postgresql_where=text("status IN ('active', 'trialing', 'past_due')"),
            sqlite_where=text("status IN ('active', 'trialing', 'past_due')"),
        ),
        Index(
            "ix_subscriptions_business_status",
            "business_id",
            "status",
        ),
        Index(
            "ix_subscriptions_provider_customer",
            "billing_provider",
            "provider_customer_id",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    plan_name = db.Column(db.String(100), nullable=False)
    billing_provider = db.Column(db.String(20), nullable=False)
    provider_customer_id = db.Column(db.String(255), nullable=True)
    provider_subscription_id = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="incomplete")
    billing_interval = db.Column(db.String(20), nullable=False)
    current_period_start = db.Column(db.DateTime(timezone=True), nullable=True)
    current_period_end = db.Column(db.DateTime(timezone=True), nullable=True)
    trial_ends_at = db.Column(db.DateTime(timezone=True), nullable=True)
    cancelled_at = db.Column(db.DateTime(timezone=True), nullable=True)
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

    business = db.relationship("Business", back_populates="subscriptions")

    def __repr__(self):
        return f"<Subscription {self.plan_name!r} status={self.status!r}>"
