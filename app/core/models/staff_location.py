from datetime import datetime, UTC

from sqlalchemy import ForeignKeyConstraint, Index

from app.extensions import db


class StaffLocation(db.Model):
    __tablename__ = "staff_locations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "staff_id"],
            ["staff.business_id", "staff.id"],
            ondelete="CASCADE",
            name="fk_staff_locations_staff",
        ),
        ForeignKeyConstraint(
            ["business_id", "location_id"],
            ["business_locations.business_id", "business_locations.id"],
            ondelete="RESTRICT",
            name="fk_staff_locations_location",
        ),
        Index(
            "ix_staff_locations_business_location_active",
            "business_id",
            "location_id",
            "is_active",
        ),
    )

    business_id = db.Column(db.String(36), primary_key=True)
    staff_id = db.Column(db.String(36), primary_key=True)
    location_id = db.Column(db.String(36), primary_key=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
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

    staff = db.relationship(
        "Staff",
        primaryjoin=(
            "and_(StaffLocation.business_id == Staff.business_id, "
            "StaffLocation.staff_id == Staff.id)"
        ),
        foreign_keys="[StaffLocation.business_id, StaffLocation.staff_id]",
        viewonly=True,
    )
    location = db.relationship(
        "BusinessLocation",
        primaryjoin=(
            "and_(StaffLocation.business_id == "
            "BusinessLocation.business_id, "
            "StaffLocation.location_id == BusinessLocation.id)"
        ),
        foreign_keys=("[StaffLocation.business_id, StaffLocation.location_id]"),
        viewonly=True,
    )
