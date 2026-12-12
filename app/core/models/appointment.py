import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, UTC
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    column,
    event,
    func,
    text,
)
from sqlalchemy import (
    inspect as sa_inspect,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Session, object_session, validates
from sqlalchemy.orm.attributes import NO_VALUE

from app.extensions import db

APPOINTMENT_TRANSITIONS = {
    "pending": frozenset({"confirmed", "cancelled", "rescheduled"}),
    "confirmed": frozenset({"completed", "cancelled", "no_show", "rescheduled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
    "no_show": frozenset(),
    "rescheduled": frozenset(),
}

_BUFFERED_RANGE = func.tstzrange(
    column("buffered_start_at"),
    column("buffered_end_at"),
    "[)",
)


def _without_autoflush(instance):
    session = object_session(instance)
    return session.no_autoflush if session is not None else nullcontext()


def _persisted_service_id(instance, state):
    service_id = state.attrs.service_id.loaded_value
    if service_id is NO_VALUE and state.persistent:
        return instance.service_id
    return service_id


class Appointment(db.Model):
    __tablename__ = "appointments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="RESTRICT",
            name="fk_appointments_business",
        ),
        ForeignKeyConstraint(
            ["business_id", "customer_id"],
            ["customers.business_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_appointments_business_customer",
        ),
        ForeignKeyConstraint(
            ["business_id", "service_id"],
            ["services.business_id", "services.id"],
            ondelete="RESTRICT",
            name="fk_appointments_business_service",
        ),
        ForeignKeyConstraint(
            ["business_id", "staff_id"],
            ["staff.business_id", "staff.id"],
            ondelete="RESTRICT",
            name="fk_appointments_business_staff",
        ),
        ForeignKeyConstraint(
            ["business_id", "conversation_id"],
            ["conversations.business_id", "conversations.id"],
            ondelete="RESTRICT",
            name="fk_appointments_business_conversation",
        ),
        ForeignKeyConstraint(
            ["business_id", "location_id"],
            ["business_locations.business_id", "business_locations.id"],
            ondelete="RESTRICT",
            name="fk_appointments_business_location",
        ),
        ForeignKeyConstraint(
            ["business_id", "staff_id", "service_id"],
            [
                "staff_services.business_id",
                "staff_services.staff_id",
                "staff_services.service_id",
            ],
            ondelete="RESTRICT",
            name="fk_appointments_staff_service_assignment",
        ),
        UniqueConstraint("business_id", "id", name="uq_appointments_business_id"),
        UniqueConstraint(
            "business_id",
            "appointment_number",
            name="uq_appointments_business_number",
        ),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'completed', 'cancelled', "
            "'no_show', 'rescheduled')",
            name="ck_appointments_status",
        ),
        CheckConstraint(
            "booking_source IN ('website', 'whatsapp', 'instagram', 'voice', "
            "'dashboard', 'other')",
            name="ck_appointments_booking_source",
        ),
        CheckConstraint("end_at > start_at", name="ck_appointments_time_range"),
        CheckConstraint(
            "duration_minutes_snapshot > 0 "
            "AND buffer_before_minutes_snapshot >= 0 "
            "AND buffer_after_minutes_snapshot >= 0 "
            "AND service_price_snapshot >= 0",
            name="ck_appointments_snapshots_nonnegative",
        ),
        CheckConstraint(
            "NOT requires_staff_snapshot OR staff_id IS NOT NULL",
            name="ck_appointments_required_staff_assigned",
        ),
        CheckConstraint(
            "end_at = start_at + duration_minutes_snapshot * INTERVAL '1 minute'",
            name="ck_appointments_duration_matches_time",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "start_at - buffered_start_at = "
            "buffer_before_minutes_snapshot * INTERVAL '1 minute'",
            name="ck_appointments_buffer_before_consistent",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "buffered_end_at - end_at = "
            "buffer_after_minutes_snapshot * INTERVAL '1 minute'",
            name="ck_appointments_buffer_after_consistent",
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_appointments_business_status_start",
            "business_id",
            "status",
            "start_at",
        ),
        Index(
            "ix_appointments_business_customer_start",
            "business_id",
            "customer_id",
            "start_at",
        ),
        Index(
            "ix_appointments_business_staff_start",
            "business_id",
            "staff_id",
            "start_at",
        ),
        Index(
            "ix_appointments_business_service_start",
            "business_id",
            "service_id",
            "start_at",
        ),
        Index(
            "ix_appointments_business_conversation",
            "business_id",
            "conversation_id",
        ),
        Index(
            "ix_appointments_business_location",
            "business_id",
            "location_id",
        ),
        ExcludeConstraint(
            ("business_id", "="),
            ("staff_id", "="),
            (_BUFFERED_RANGE, "&&"),
            where=text("staff_id IS NOT NULL AND status IN ('pending', 'confirmed')"),
            using="gist",
            name="ex_appointments_staff_no_overlap",
        ).ddl_if(dialect="postgresql"),
        ExcludeConstraint(
            ("business_id", "="),
            ("customer_id", "="),
            (_BUFFERED_RANGE, "&&"),
            where=text(
                "customer_id IS NOT NULL AND status IN ('pending', 'confirmed')"
            ),
            using="gist",
            name="ex_appointments_customer_no_overlap",
        ).ddl_if(dialect="postgresql"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(db.String(36), nullable=False)
    customer_id = db.Column(db.String(36), nullable=True)
    service_id = db.Column(db.String(36), nullable=False)
    staff_id = db.Column(db.String(36), nullable=True)
    location_id = db.Column(db.String(36), nullable=True)
    conversation_id = db.Column(db.String(36), nullable=True)
    appointment_number = db.Column(db.String(50), nullable=False)
    customer_name_snapshot = db.Column(db.String(200), nullable=False)
    customer_email_snapshot = db.Column(db.String(255), nullable=True)
    customer_phone_snapshot = db.Column(db.String(30), nullable=True)
    service_name_snapshot = db.Column(db.String(150), nullable=False)
    service_price_snapshot = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    duration_minutes_snapshot = db.Column(db.Integer, nullable=False)
    buffer_before_minutes_snapshot = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )
    buffer_after_minutes_snapshot = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )
    requires_staff_snapshot = db.Column(db.Boolean, nullable=False, default=True)
    staff_name_snapshot = db.Column(db.String(150), nullable=True)
    start_at = db.Column(db.DateTime(timezone=True), nullable=False)
    end_at = db.Column(db.DateTime(timezone=True), nullable=False)
    buffered_start_at = db.Column(db.DateTime(timezone=True), nullable=False)
    buffered_end_at = db.Column(db.DateTime(timezone=True), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")
    booking_source = db.Column(db.String(20), nullable=False, default="other")
    customer_notes = db.Column(db.Text, nullable=True)
    internal_notes = db.Column(db.Text, nullable=True)
    cancellation_reason = db.Column(db.Text, nullable=True)
    cancelled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    confirmed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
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

    business = db.relationship("Business", back_populates="appointments")
    customer = db.relationship(
        "Customer",
        primaryjoin=(
            "and_(Appointment.business_id == Customer.business_id, "
            "Appointment.customer_id == Customer.id)"
        ),
        foreign_keys="[Appointment.customer_id]",
        back_populates="appointments",
    )
    service = db.relationship(
        "Service",
        primaryjoin=(
            "and_(Appointment.business_id == Service.business_id, "
            "Appointment.service_id == Service.id)"
        ),
        foreign_keys="[Appointment.service_id]",
        back_populates="appointments",
    )
    staff = db.relationship(
        "Staff",
        primaryjoin=(
            "and_(Appointment.business_id == Staff.business_id, "
            "Appointment.staff_id == Staff.id)"
        ),
        foreign_keys="[Appointment.staff_id]",
        back_populates="appointments",
    )
    location = db.relationship(
        "BusinessLocation",
        primaryjoin=(
            "and_(Appointment.business_id == BusinessLocation.business_id, "
            "Appointment.location_id == BusinessLocation.id)"
        ),
        foreign_keys="[Appointment.location_id]",
    )
    conversation = db.relationship(
        "Conversation",
        primaryjoin=(
            "and_(Appointment.business_id == Conversation.business_id, "
            "Appointment.conversation_id == Conversation.id)"
        ),
        foreign_keys="[Appointment.conversation_id]",
        back_populates="appointments",
    )

    @validates("service")
    def snapshot_service(self, key, service):
        if service is None:
            raise ValueError("An appointment must retain its service.")

        state = sa_inspect(self)
        if state.persistent or state.detached:
            current_service_id = _persisted_service_id(self, state)
            if current_service_id is NO_VALUE or service.id != current_service_id:
                raise ValueError(
                    "A persisted appointment's service cannot be changed; "
                    "create a new appointment to preserve its history."
                )
            return service

        with _without_autoflush(service):
            self.service_name_snapshot = service.name
            self.service_price_snapshot = service.price or Decimal("0.00")
            self.currency = service.currency
            self.duration_minutes_snapshot = service.duration_minutes
            self.buffer_before_minutes_snapshot = service.buffer_before_minutes or 0
            self.buffer_after_minutes_snapshot = service.buffer_after_minutes or 0
            self.requires_staff_snapshot = (
                True if service.requires_staff is None else service.requires_staff
            )
        return service

    @validates("service_id")
    def protect_persisted_service_id(self, key, service_id):
        state = sa_inspect(self)
        if state.persistent or state.detached:
            current_service_id = _persisted_service_id(self, state)
            if current_service_id is NO_VALUE or service_id != current_service_id:
                raise ValueError(
                    "A persisted appointment's service cannot be changed; "
                    "create a new appointment to preserve its history."
                )
        return service_id

    @validates("customer")
    def snapshot_customer(self, key, customer):
        if customer is not None:
            with _without_autoflush(customer):
                if not self.customer_name_snapshot:
                    name = " ".join(
                        part
                        for part in (customer.first_name, customer.last_name)
                        if part
                    )
                    self.customer_name_snapshot = (
                        name or customer.email or customer.phone or "Customer"
                    )
                if not self.customer_email_snapshot:
                    self.customer_email_snapshot = customer.email
                if not self.customer_phone_snapshot:
                    self.customer_phone_snapshot = customer.phone
        return customer

    @validates("staff")
    def snapshot_staff(self, key, staff):
        if staff is not None and not self.staff_name_snapshot:
            with _without_autoflush(staff):
                self.staff_name_snapshot = staff.display_name or staff.full_name
        return staff

    @validates("start_at", "end_at", "cancelled_at", "confirmed_at", "completed_at")
    def normalize_timestamp(self, key, value):
        if value is None:
            return None
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError(f"{key} must be timezone-aware.")
        return value.astimezone(UTC)

    @validates("buffered_start_at", "buffered_end_at")
    def prevent_manual_buffered_timestamp_changes(self, key, value):
        if not getattr(self, "_setting_buffered_timestamps", False):
            raise ValueError(
                "Buffered appointment timestamps are calculated automatically."
            )
        return value

    @property
    def calculated_end_at(self):
        if self.start_at is None or self.duration_minutes_snapshot is None:
            return None
        return self.start_at + timedelta(minutes=self.duration_minutes_snapshot)

    def transition_to(self, new_status, *, at=None):
        current_status = self.status or "pending"
        if new_status not in APPOINTMENT_TRANSITIONS.get(current_status, ()):
            raise ValueError(
                f"Cannot transition appointment from {current_status!r} "
                f"to {new_status!r}."
            )
        timestamp = at or datetime.now(UTC)
        if not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
            raise ValueError("Transition timestamps must be timezone-aware.")
        timestamp = timestamp.astimezone(UTC)
        if new_status == "confirmed":
            self.confirmed_at = timestamp
        elif new_status == "completed":
            self.completed_at = timestamp
        elif new_status == "cancelled":
            self.cancelled_at = timestamp
        self.status = new_status

    def __repr__(self):
        return (
            f"<Appointment {self.appointment_number!r} "
            f"business_id={self.business_id!r} status={self.status!r}>"
        )


@event.listens_for(Appointment, "before_insert")
@event.listens_for(Appointment, "before_update")
def maintain_buffered_timestamps(mapper, connection, appointment):
    if appointment.start_at is None or appointment.end_at is None:
        return

    start_at = appointment.start_at
    end_at = appointment.end_at
    persisted = sa_inspect(appointment).persistent
    if not isinstance(start_at, datetime) or not isinstance(end_at, datetime):
        raise TypeError("Appointment timestamps must be datetime values.")
    if start_at.utcoffset() is None or end_at.utcoffset() is None:
        if not persisted:
            raise ValueError("Appointment timestamps must be timezone-aware.")
        # SQLite drops timezone metadata; ORM writes have already normalized to UTC.
        start_at = start_at.replace(tzinfo=UTC)
        end_at = end_at.replace(tzinfo=UTC)

    before_minutes = appointment.buffer_before_minutes_snapshot
    after_minutes = appointment.buffer_after_minutes_snapshot
    before_minutes = 0 if before_minutes is None else before_minutes
    after_minutes = 0 if after_minutes is None else after_minutes

    appointment._setting_buffered_timestamps = True
    try:
        appointment.buffered_start_at = start_at.astimezone(UTC) - timedelta(
            minutes=before_minutes
        )
        appointment.buffered_end_at = end_at.astimezone(UTC) + timedelta(
            minutes=after_minutes
        )
    finally:
        appointment._setting_buffered_timestamps = False


class AppointmentHistoryDeletionError(RuntimeError):
    """Raised when an application operation attempts to hard-delete history."""


@event.listens_for(Session, "before_flush")
def prevent_appointment_deletion(session, flush_context, instances):
    if any(isinstance(instance, Appointment) for instance in session.deleted):
        raise AppointmentHistoryDeletionError(
            "Appointments are retained; change their status instead of deleting."
        )


@event.listens_for(Session, "do_orm_execute")
def prevent_appointment_bulk_delete(orm_execute_state):
    if not orm_execute_state.is_delete:
        return
    table = getattr(orm_execute_state.statement, "table", None)
    if table is not None and table.name == Appointment.__tablename__:
        raise AppointmentHistoryDeletionError(
            "Appointments are retained; change their status instead of deleting."
        )
