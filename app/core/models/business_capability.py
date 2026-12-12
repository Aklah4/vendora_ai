from datetime import datetime, UTC

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index

from app.extensions import db


class BusinessCapability(db.Model):
    __tablename__ = "business_capabilities"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_business_capabilities_business",
        ),
        ForeignKeyConstraint(
            ["business_id", "updated_by_user_id"],
            ["users.business_id", "users.id"],
            ondelete="RESTRICT",
            name="fk_business_capabilities_updated_by_user",
        ),
        CheckConstraint(
            "capability_key IN ('products', 'services')",
            name="ck_business_capabilities_key",
        ),
        CheckConstraint(
            "state IN ('pending', 'enabled', 'disabled')",
            name="ck_business_capabilities_state",
        ),
        Index(
            "ix_business_capabilities_business_state",
            "business_id",
            "state",
        ),
    )

    business_id = db.Column(
        db.String(36),
        primary_key=True,
    )
    capability_key = db.Column(db.String(30), primary_key=True)
    state = db.Column(db.String(20), nullable=False, default="pending")
    updated_by_user_id = db.Column(db.String(36), nullable=True)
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

    business = db.relationship(
        "Business",
        back_populates="capabilities",
        foreign_keys="[BusinessCapability.business_id]",
    )
    updated_by_user = db.relationship(
        "User",
        primaryjoin=(
            "and_(BusinessCapability.business_id == User.business_id, "
            "BusinessCapability.updated_by_user_id == User.id)"
        ),
        foreign_keys=(
            "[BusinessCapability.business_id, BusinessCapability.updated_by_user_id]"
        ),
        viewonly=True,
    )

    def __repr__(self):
        return (
            f"<BusinessCapability business_id={self.business_id!r} "
            f"key={self.capability_key!r} state={self.state!r}>"
        )
