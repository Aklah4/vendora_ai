import uuid
from datetime import datetime, timezone

from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.ext.mutable import MutableDict

from app.extensions import db


class Knowledge(db.Model):
    __tablename__ = "knowledge"
    __table_args__ = (
        UniqueConstraint("business_id", "id", name="uq_knowledge_business_id"),
        Index("ix_knowledge_business_active", "business_id", "is_active"),
        Index("ix_knowledge_business_source", "business_id", "source_type"),
    )

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id = db.Column(
        db.String(36),
        db.ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    source_type = db.Column(db.String(30), nullable=False, default="faq")
    source_url = db.Column(db.String(2048), nullable=True)
    metadata_json = db.Column(
        "metadata",
        MutableDict.as_mutable(db.JSON),
        nullable=False,
        default=dict,
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)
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

    business = db.relationship("Business", back_populates="knowledge_entries")

    def __repr__(self):
        return f"<Knowledge {self.title!r} business_id={self.business_id!r}>"
