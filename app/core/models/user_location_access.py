from datetime import datetime, UTC

from sqlalchemy import ForeignKeyConstraint, Index

from app.extensions import db


class UserLocationAccess(db.Model):
    __tablename__ = "user_location_access"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "user_id"],
            ["users.business_id", "users.id"],
            ondelete="CASCADE",
            name="fk_user_location_access_user",
        ),
        ForeignKeyConstraint(
            ["business_id", "location_id"],
            ["business_locations.business_id", "business_locations.id"],
            ondelete="RESTRICT",
            name="fk_user_location_access_location",
        ),
        Index(
            "ix_user_location_access_business_location_active",
            "business_id",
            "location_id",
            "is_active",
        ),
    )

    business_id = db.Column(db.String(36), primary_key=True)
    user_id = db.Column(db.String(36), primary_key=True)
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

    user = db.relationship(
        "User",
        primaryjoin=(
            "and_(UserLocationAccess.business_id == User.business_id, "
            "UserLocationAccess.user_id == User.id)"
        ),
        foreign_keys="[UserLocationAccess.business_id, UserLocationAccess.user_id]",
        viewonly=True,
    )
    location = db.relationship(
        "BusinessLocation",
        primaryjoin=(
            "and_(UserLocationAccess.business_id == "
            "BusinessLocation.business_id, "
            "UserLocationAccess.location_id == BusinessLocation.id)"
        ),
        foreign_keys=(
            "[UserLocationAccess.business_id, UserLocationAccess.location_id]"
        ),
        viewonly=True,
    )
