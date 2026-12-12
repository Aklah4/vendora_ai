import uuid
from datetime import datetime, UTC

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import validates

from app.core.location_slugs import normalize_location_slug
from app.extensions import db


class BusinessLocation(db.Model):
    __tablename__ = "business_locations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_business_locations_business",
        ),
        UniqueConstraint(
            "business_id",
            "id",
            name="uq_business_locations_business_id",
        ),
        UniqueConstraint(
            "business_id",
            "slug",
            name="uq_business_locations_business_slug",
        ),
        CheckConstraint(
            "status IN ('active', 'inactive')",
            name="ck_business_locations_status",
        ),
        CheckConstraint(
            "NOT is_default OR status = 'active'",
            name="ck_business_locations_default_active",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_business_locations_version_positive",
        ),
        CheckConstraint(
            "slug <> '' AND slug = lower(trim(slug))",
            name="ck_business_locations_slug_lower_trimmed",
        ),
        CheckConstraint(
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'",
            name="ck_business_locations_slug_canonical",
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_business_locations_business_status",
            "business_id",
            "status",
        ),
        Index(
            "uq_business_locations_one_active_default",
            "business_id",
            unique=True,
            postgresql_where=text("is_default AND status = 'active'"),
            sqlite_where=text("is_default = 1 AND status = 'active'"),
        ),
    )

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    business_id = db.Column(db.String(36), nullable=False)
    slug = db.Column(db.String(180), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    contact_name = db.Column(db.String(150), nullable=True)
    email = db.Column(db.String(255), nullable=True)
    phone = db.Column(db.String(30), nullable=True)
    address_line1 = db.Column(db.String(255), nullable=True)
    address_line2 = db.Column(db.String(255), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    region = db.Column(db.String(100), nullable=True)
    postal_code = db.Column(db.String(30), nullable=True)
    country_code = db.Column(db.String(2), nullable=True)
    timezone = db.Column(db.String(50), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="active")
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    version = db.Column(db.Integer, nullable=False, default=1)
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

    __mapper_args__ = {"version_id_col": version}

    business = db.relationship("Business", back_populates="locations")
    user_accesses = db.relationship(
        "UserLocationAccess",
        primaryjoin=(
            "and_(BusinessLocation.business_id == "
            "UserLocationAccess.business_id, "
            "BusinessLocation.id == UserLocationAccess.location_id)"
        ),
        foreign_keys=(
            "[UserLocationAccess.business_id, UserLocationAccess.location_id]"
        ),
        viewonly=True,
    )
    staff_assignments = db.relationship(
        "StaffLocation",
        primaryjoin=(
            "and_(BusinessLocation.business_id == StaffLocation.business_id, "
            "BusinessLocation.id == StaffLocation.location_id)"
        ),
        foreign_keys=("[StaffLocation.business_id, StaffLocation.location_id]"),
        viewonly=True,
    )
    appointments = db.relationship(
        "Appointment",
        primaryjoin=(
            "and_(BusinessLocation.business_id == Appointment.business_id, "
            "BusinessLocation.id == Appointment.location_id)"
        ),
        foreign_keys="[Appointment.location_id]",
        viewonly=True,
    )

    @validates("business")
    def default_timezone_from_business(self, key, business):
        if not self.timezone:
            self.timezone = business.timezone
        return business

    @validates("slug")
    def canonicalize_slug(self, key, slug):
        return normalize_location_slug(slug)

    def __repr__(self):
        return f"<BusinessLocation {self.slug!r} business_id={self.business_id!r}>"
