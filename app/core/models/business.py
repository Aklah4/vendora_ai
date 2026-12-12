import uuid
from datetime import datetime, UTC

from app.extensions import db


class Business(db.Model):
    __tablename__ = "businesses"

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    name = db.Column(db.String(150), nullable=False)
    slug = db.Column(db.String(180), nullable=False, unique=True)
    description = db.Column(db.Text, nullable=True)
    email = db.Column(db.String(255), nullable=True)
    phone = db.Column(db.String(30), nullable=True)
    website = db.Column(db.String(255), nullable=True)
    mailing_address_line1 = db.Column(db.String(255), nullable=True)
    mailing_address_line2 = db.Column(db.String(255), nullable=True)
    mailing_city = db.Column(db.String(100), nullable=True)
    mailing_region = db.Column(db.String(100), nullable=True)
    mailing_postal_code = db.Column(db.String(30), nullable=True)
    mailing_country_code = db.Column(db.String(2), nullable=True)
    timezone = db.Column(db.String(50), nullable=False, default="UTC")
    currency = db.Column(db.String(3), nullable=False, default="CAD")
    status = db.Column(db.String(20), nullable=False, default="active")
    capabilities_configured_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )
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

    users = db.relationship(
        "User",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    capabilities = db.relationship(
        "BusinessCapability",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    locations = db.relationship(
        "BusinessLocation",
        back_populates="business",
        cascade="all, delete",
        passive_deletes=True,
    )
    agents = db.relationship(
        "Agent",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    products = db.relationship(
        "Product",
        back_populates="business",
        cascade="all, delete-orphan",
    )
    services = db.relationship(
        "Service",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    staff_members = db.relationship(
        "Staff",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    business_hours = db.relationship(
        "BusinessHours",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    staff_availability = db.relationship(
        "StaffAvailability",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    availability_exceptions = db.relationship(
        "AvailabilityException",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    customers = db.relationship(
        "Customer",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    conversations = db.relationship(
        "Conversation",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    orders = db.relationship(
        "Order",
        back_populates="business",
        passive_deletes="all",
    )
    knowledge_entries = db.relationship(
        "Knowledge",
        back_populates="business",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    subscriptions = db.relationship(
        "Subscription",
        back_populates="business",
        passive_deletes="all",
    )
    usage_records = db.relationship(
        "Usage",
        back_populates="business",
        passive_deletes="all",
    )
    appointments = db.relationship(
        "Appointment",
        back_populates="business",
        passive_deletes="all",
    )

    def __repr__(self):
        return f"<Business {self.slug!r}>"
