import uuid
from datetime import datetime, UTC

from sqlalchemy import ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.orm import relationship

from app.core.models.service import staff_services
from app.extensions import db


class Staff(db.Model):
    __tablename__ = "staff"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_staff_business",
        ),
        ForeignKeyConstraint(
            ["business_id", "user_id"],
            ["users.business_id", "users.id"],
            ondelete="RESTRICT",
            name="fk_staff_business_user",
        ),
        UniqueConstraint("business_id", "id", name="uq_staff_business_id"),
        UniqueConstraint("business_id", "user_id", name="uq_staff_business_user"),
        Index("ix_staff_business_active", "business_id", "active"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(db.String(36), nullable=False)
    user_id = db.Column(db.String(36), nullable=True)
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255), nullable=True)
    phone = db.Column(db.String(30), nullable=True)
    display_name = db.Column(db.String(150), nullable=True)
    bio = db.Column(db.Text, nullable=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    business = db.relationship("Business", back_populates="staff_members")
    user = db.relationship(
        "User",
        primaryjoin=(
            "and_(Staff.business_id == User.business_id, Staff.user_id == User.id)"
        ),
        foreign_keys="[Staff.user_id]",
    )
    services = relationship(
        "Service",
        secondary=staff_services,
        back_populates="staff",
        lazy="selectin",
    )
    availability = db.relationship(
        "StaffAvailability",
        primaryjoin=(
            "and_(Staff.business_id == StaffAvailability.business_id, "
            "Staff.id == StaffAvailability.staff_id)"
        ),
        foreign_keys="[StaffAvailability.staff_id]",
        back_populates="staff",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    availability_exceptions = db.relationship(
        "AvailabilityException",
        primaryjoin=(
            "and_(Staff.business_id == AvailabilityException.business_id, "
            "Staff.id == AvailabilityException.staff_id)"
        ),
        foreign_keys="[AvailabilityException.staff_id]",
        back_populates="staff",
        passive_deletes=True,
    )
    location_assignments = relationship(
        "StaffLocation",
        primaryjoin=(
            "and_(Staff.business_id == StaffLocation.business_id, "
            "Staff.id == StaffLocation.staff_id)"
        ),
        foreign_keys="[StaffLocation.business_id, StaffLocation.staff_id]",
        viewonly=True,
    )
    appointments = db.relationship(
        "Appointment",
        primaryjoin=(
            "and_(Staff.business_id == Appointment.business_id, "
            "Staff.id == Appointment.staff_id)"
        ),
        foreign_keys="[Appointment.staff_id]",
        back_populates="staff",
        passive_deletes="all",
    )

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def __repr__(self):
        return f"<Staff {self.display_name or self.full_name!r}>"
