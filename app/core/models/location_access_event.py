import uuid
from datetime import datetime, UTC

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, event

from app.extensions import db


class LocationAccessEvent(db.Model):
    __tablename__ = "location_access_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id", "location_id"],
            ["business_locations.business_id", "business_locations.id"],
            ondelete="RESTRICT",
            name="fk_location_access_events_location",
        ),
        ForeignKeyConstraint(
            ["business_id", "subject_user_id"],
            ["users.business_id", "users.id"],
            ondelete="RESTRICT",
            name="fk_location_access_events_subject_user",
        ),
        ForeignKeyConstraint(
            ["business_id", "actor_user_id"],
            ["users.business_id", "users.id"],
            ondelete="RESTRICT",
            name="fk_location_access_events_actor_user",
        ),
        CheckConstraint(
            "action IN ('granted', 'revoked')",
            name="ck_location_access_events_action",
        ),
        Index(
            "ix_location_access_events_business_location_created",
            "business_id",
            "location_id",
            "created_at",
        ),
    )

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    business_id = db.Column(db.String(36), nullable=False)
    location_id = db.Column(db.String(36), nullable=False)
    subject_user_id = db.Column(db.String(36), nullable=False)
    actor_user_id = db.Column(db.String(36), nullable=False)
    action = db.Column(db.String(16), nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


@event.listens_for(LocationAccessEvent, "before_update")
@event.listens_for(LocationAccessEvent, "before_delete")
def _reject_event_mutation(_mapper, _connection, _target):
    raise ValueError("Location access audit events are append-only.")
