import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.models import Business, BusinessCapability, User
from app.extensions import db

_SLUG_RETRIES = 5
_MAX_SLUG_LENGTH = 180


class RegistrationConflictError(Exception):
    """Raised when registration conflicts with an existing database record."""


class RegistrationPersistenceError(Exception):
    """Raised when registration cannot be saved due to a database failure."""


def _slug_base(business_name):
    ascii_name = (
        unicodedata.normalize("NFKD", business_name)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    return slug[:_MAX_SLUG_LENGTH].rstrip("-") or "business"


def _next_available_slug(base):
    slugs = set(
        db.session.scalars(
            select(Business.slug).where(
                (Business.slug == base) | Business.slug.like(f"{base}-%")
            )
        ).all()
    )
    if base not in slugs:
        return base

    suffix_number = 2
    while True:
        suffix = f"-{suffix_number}"
        candidate = f"{base[: _MAX_SLUG_LENGTH - len(suffix)].rstrip('-')}{suffix}"
        if candidate not in slugs:
            return candidate
        suffix_number += 1


def register_business_owner(*, business_name, first_name, last_name, email, password):
    slug_base = _slug_base(business_name)

    for attempt in range(_SLUG_RETRIES):
        slug = None
        try:
            slug = _next_available_slug(slug_base)
            business = Business(
                name=business_name,
                slug=slug,
            )
            db.session.add(business)
            db.session.flush()

            db.session.add_all(
                [
                    BusinessCapability(
                        business_id=business.id,
                        capability_key=capability_key,
                        state="pending",
                    )
                    for capability_key in ("products", "services")
                ]
            )

            user = User(
                business_id=business.id,
                first_name=first_name,
                last_name=last_name,
                email=email,
                role="owner",
                status="active",
                email_verified=False,
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            return business, user
        except IntegrityError:
            db.session.rollback()
            if slug is None:
                raise RegistrationConflictError from None
            try:
                slug_is_taken = (
                    db.session.scalar(select(Business.id).where(Business.slug == slug))
                    is not None
                )
            except SQLAlchemyError:
                db.session.rollback()
                raise RegistrationPersistenceError from None
            db.session.rollback()
            if slug_is_taken and attempt < _SLUG_RETRIES - 1:
                continue
            raise RegistrationConflictError from None
        except SQLAlchemyError:
            db.session.rollback()
            raise RegistrationPersistenceError from None
        except Exception:
            db.session.rollback()
            raise

    raise RegistrationConflictError
