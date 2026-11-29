import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship, validates

from app.extensions import db

staff_services = db.Table(
    "staff_services",
    db.Column("business_id", db.String(36), primary_key=True),
    db.Column("staff_id", db.String(36), primary_key=True),
    db.Column("service_id", db.String(36), primary_key=True),
    ForeignKeyConstraint(
        ["business_id", "staff_id"],
        ["staff.business_id", "staff.id"],
        ondelete="CASCADE",
        name="fk_staff_services_business_staff",
    ),
    ForeignKeyConstraint(
        ["business_id", "service_id"],
        ["services.business_id", "services.id"],
        ondelete="CASCADE",
        name="fk_staff_services_business_service",
    ),
    Index(
        "ix_staff_services_business_service",
        "business_id",
        "service_id",
        "staff_id",
    ),
)


class Service(db.Model):
    __tablename__ = "services"
    __table_args__ = (
        UniqueConstraint("business_id", "id", name="uq_services_business_id"),
        UniqueConstraint("business_id", "slug", name="uq_services_business_slug"),
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_services_business",
        ),
        CheckConstraint("duration_minutes > 0", name="ck_services_duration_positive"),
        CheckConstraint(
            "buffer_before_minutes >= 0 AND buffer_after_minutes >= 0",
            name="ck_services_buffers_nonnegative",
        ),
        CheckConstraint("price >= 0", name="ck_services_price_nonnegative"),
        CheckConstraint(
            "minimum_notice_minutes >= 0 AND maximum_advance_days > 0 "
            "AND cancellation_notice_hours >= 0",
            name="ck_services_booking_windows",
        ),
        Index(
            "ix_services_business_booking",
            "business_id",
            "active",
            "booking_enabled",
        ),
        Index("ix_services_business_category", "business_id", "category"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(db.String(36), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    slug = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text, nullable=True)
    category = db.Column(db.String(100), nullable=True)
    duration_minutes = db.Column(db.Integer, nullable=False)
    buffer_before_minutes = db.Column(db.Integer, nullable=False, default=0)
    buffer_after_minutes = db.Column(db.Integer, nullable=False, default=0)
    price = db.Column(
        db.Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    currency = db.Column(db.String(3), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    booking_enabled = db.Column(db.Boolean, nullable=False, default=True)
    requires_staff = db.Column(db.Boolean, nullable=False, default=True)
    minimum_notice_minutes = db.Column(db.Integer, nullable=False, default=0)
    maximum_advance_days = db.Column(db.Integer, nullable=False, default=365)
    cancellation_notice_hours = db.Column(db.Integer, nullable=False, default=24)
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

    business = db.relationship("Business", back_populates="services")
    staff = relationship(
        "Staff",
        secondary=staff_services,
        back_populates="services",
        lazy="selectin",
    )
    appointments = db.relationship(
        "Appointment",
        primaryjoin=(
            "and_(Service.business_id == Appointment.business_id, "
            "Service.id == Appointment.service_id)"
        ),
        foreign_keys="[Appointment.service_id]",
        back_populates="service",
        passive_deletes="all",
    )

    @validates("business")
    def default_currency_from_business(self, key, business):
        if not self.currency:
            self.currency = business.currency or "CAD"
        return business

    def __repr__(self):
        return f"<Service {self.name!r} business_id={self.business_id!r}>"
