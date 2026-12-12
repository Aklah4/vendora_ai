import uuid
from datetime import datetime, UTC

from sqlalchemy import CheckConstraint, Index, UniqueConstraint, text
from sqlalchemy.orm import relationship, validates

from app.extensions import bcrypt, db


class User(db.Model):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        UniqueConstraint("business_id", "id", name="uq_users_business_id"),
        CheckConstraint(
            "role IN ('owner', 'admin', 'staff')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "status IN ('active', 'inactive', 'suspended')",
            name="ck_users_status",
        ),
        CheckConstraint(
            "token_version >= 0",
            name="ck_users_token_version_nonnegative",
        ),
        CheckConstraint(
            "length(trim(email)) > 0 AND email = lower(trim(email))",
            name="ck_users_email_normalized",
        ),
        Index("ix_users_business_role", "business_id", "role"),
        Index("ix_users_business_status", "business_id", "status"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="staff")
    status = db.Column(db.String(20), nullable=False, default="active")
    token_version = db.Column(
        db.Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    email_verified = db.Column(db.Boolean, nullable=False, default=False)
    last_login_at = db.Column(db.DateTime(timezone=True), nullable=True)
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

    business = db.relationship("Business", back_populates="users")
    assigned_conversations = db.relationship(
        "Conversation",
        primaryjoin=(
            "and_(User.business_id == Conversation.business_id, "
            "User.id == Conversation.assigned_user_id)"
        ),
        foreign_keys="[Conversation.assigned_user_id]",
        back_populates="assigned_user",
        passive_deletes=True,
    )
    location_accesses = relationship(
        "UserLocationAccess",
        primaryjoin=(
            "and_(User.business_id == UserLocationAccess.business_id, "
            "User.id == UserLocationAccess.user_id)"
        ),
        foreign_keys=("[UserLocationAccess.business_id, UserLocationAccess.user_id]"),
        viewonly=True,
    )

    @validates("email")
    def normalize_email(self, key, email):
        if not isinstance(email, str):
            raise TypeError("Email must be a string.")
        normalized_email = email.strip().lower()
        if not normalized_email:
            raise ValueError("Email must not be empty.")
        return normalized_email

    def set_password(self, password):
        if not isinstance(password, str) or not password:
            raise ValueError("Password must be a non-empty string.")
        self.password_hash = bcrypt.generate_password_hash(password).decode("utf-8")

    def check_password(self, password):
        if (
            self.status != "active"
            or not self.password_hash
            or not isinstance(password, str)
        ):
            return False
        return bcrypt.check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f"<User {self.email!r} business_id={self.business_id!r}>"
