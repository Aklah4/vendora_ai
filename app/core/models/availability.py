import uuid
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import validates

from app.extensions import db


def _as_utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Availability exception timestamps must be timezone-aware.")
    return value.astimezone(timezone.utc)


def local_schedule_datetime_to_utc(business, local_date, wall_time, *, fold=0):
    """Convert a local wall-clock schedule using the business timezone."""
    if not isinstance(local_date, date) or isinstance(local_date, datetime):
        raise TypeError("local_date must be a date.")
    if not isinstance(wall_time, time) or wall_time.tzinfo is not None:
        raise TypeError("wall_time must be a timezone-naive time.")
    if fold not in (0, 1):
        raise ValueError("fold must be 0 or 1.")

    zone = ZoneInfo(business.timezone)
    naive_local = datetime.combine(local_date, wall_time)
    local = naive_local.replace(tzinfo=zone, fold=fold)
    utc_value = local.astimezone(timezone.utc)
    round_trip = utc_value.astimezone(zone).replace(tzinfo=None)
    if round_trip != naive_local:
        raise ValueError("The local time does not exist due to a timezone change.")
    return utc_value


class BusinessHours(db.Model):
    __tablename__ = "business_hours"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_business_hours_business",
        ),
        CheckConstraint(
            "day_of_week BETWEEN 0 AND 6",
            name="ck_business_hours_day_of_week",
        ),
        CheckConstraint(
            "(is_closed AND opening_time IS NULL AND closing_time IS NULL) OR "
            "(NOT is_closed AND opening_time IS NOT NULL AND "
            "closing_time IS NOT NULL AND opening_time < closing_time)",
            name="ck_business_hours_time_range",
        ),
        UniqueConstraint(
            "business_id",
            "day_of_week",
            "opening_time",
            "closing_time",
            name="uq_business_hours_interval",
        ),
        Index(
            "uq_business_hours_closed_day",
            "business_id",
            "day_of_week",
            unique=True,
            postgresql_where=text("is_closed"),
            sqlite_where=text("is_closed"),
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(db.String(36), nullable=False)
    day_of_week = db.Column(db.SmallInteger, nullable=False)
    opening_time = db.Column(db.Time(timezone=False), nullable=True)
    closing_time = db.Column(db.Time(timezone=False), nullable=True)
    is_closed = db.Column(db.Boolean, nullable=False, default=False)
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

    business = db.relationship("Business", back_populates="business_hours")

    def __repr__(self):
        return (
            f"<BusinessHours business_id={self.business_id!r} "
            f"day_of_week={self.day_of_week}>"
        )


class StaffAvailability(db.Model):
    __tablename__ = "staff_availability"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_staff_availability_business",
        ),
        ForeignKeyConstraint(
            ["business_id", "staff_id"],
            ["staff.business_id", "staff.id"],
            ondelete="CASCADE",
            name="fk_staff_availability_business_staff",
        ),
        CheckConstraint(
            "day_of_week BETWEEN 0 AND 6",
            name="ck_staff_availability_day_of_week",
        ),
        CheckConstraint(
            "start_time < end_time",
            name="ck_staff_availability_time_range",
        ),
        UniqueConstraint(
            "business_id",
            "staff_id",
            "day_of_week",
            "start_time",
            "end_time",
            name="uq_staff_availability_interval",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(db.String(36), nullable=False)
    staff_id = db.Column(db.String(36), nullable=False)
    day_of_week = db.Column(db.SmallInteger, nullable=False)
    start_time = db.Column(db.Time(timezone=False), nullable=False)
    end_time = db.Column(db.Time(timezone=False), nullable=False)
    is_available = db.Column(db.Boolean, nullable=False, default=True)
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

    business = db.relationship(
        "Business",
        back_populates="staff_availability",
        foreign_keys="[StaffAvailability.business_id]",
    )
    staff = db.relationship(
        "Staff",
        primaryjoin=(
            "and_(StaffAvailability.business_id == Staff.business_id, "
            "StaffAvailability.staff_id == Staff.id)"
        ),
        foreign_keys="[StaffAvailability.staff_id]",
        back_populates="availability",
    )

    def __repr__(self):
        return (
            f"<StaffAvailability staff_id={self.staff_id!r} "
            f"day_of_week={self.day_of_week}>"
        )


class AvailabilityException(db.Model):
    __tablename__ = "availability_exceptions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_availability_exceptions_business",
        ),
        ForeignKeyConstraint(
            ["business_id", "staff_id"],
            ["staff.business_id", "staff.id"],
            ondelete="CASCADE",
            name="fk_availability_exceptions_business_staff",
        ),
        CheckConstraint(
            "ends_at > starts_at",
            name="ck_availability_exceptions_time_range",
        ),
        CheckConstraint(
            "exception_type IN ('holiday', 'staff_leave', 'business_closure', "
            "'special_hours', 'unavailable', 'other')",
            name="ck_availability_exceptions_type",
        ),
        Index(
            "ix_availability_exceptions_business_start",
            "business_id",
            "starts_at",
        ),
        Index(
            "ix_availability_exceptions_business_staff_start",
            "business_id",
            "staff_id",
            "starts_at",
        ),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(db.String(36), nullable=False)
    staff_id = db.Column(db.String(36), nullable=True)
    exception_type = db.Column(db.String(30), nullable=False, default="other")
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    is_available = db.Column(db.Boolean, nullable=False, default=False)
    reason = db.Column(db.String(255), nullable=True)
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

    business = db.relationship(
        "Business",
        foreign_keys="[AvailabilityException.business_id]",
        back_populates="availability_exceptions",
    )
    staff = db.relationship(
        "Staff",
        primaryjoin=(
            "and_(AvailabilityException.business_id == Staff.business_id, "
            "AvailabilityException.staff_id == Staff.id)"
        ),
        foreign_keys="[AvailabilityException.staff_id]",
        back_populates="availability_exceptions",
    )

    @validates("starts_at", "ends_at")
    def normalize_exception_timestamp(self, key, value):
        return _as_utc(value)

    def __repr__(self):
        return (
            f"<AvailabilityException type={self.exception_type!r} "
            f"business_id={self.business_id!r}>"
        )
