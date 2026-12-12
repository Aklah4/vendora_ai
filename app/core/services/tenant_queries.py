from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.models.business import Business
from app.core.models.user import User
from app.core.services.authentication import AuthenticationPersistenceError
from app.extensions import db


class TenantAccessDenied(PermissionError):
    """Raised when an authenticated user cannot access a requested tenant."""


SUPPORTED_BUSINESS_ROLES = frozenset({"owner", "admin", "staff"})


@dataclass(frozen=True)
class BusinessContext:
    user_id: str
    business_id: str
    role: str


def load_business_context(authenticated_user_id):
    """Resolve the current active tenant and role from database state."""
    if not authenticated_user_id:
        raise TenantAccessDenied("An authenticated user is required.")

    try:
        membership = db.session.execute(
            select(
                User.id.label("user_id"),
                User.business_id,
                User.status,
                User.role,
                Business.status.label("business_status"),
            )
            .join(Business, User.business_id == Business.id)
            .where(User.id == authenticated_user_id)
        ).one_or_none()
    except SQLAlchemyError:
        db.session.rollback()
        raise AuthenticationPersistenceError from None

    if (
        membership is None
        or membership.status != "active"
        or membership.business_status != "active"
        or membership.role not in SUPPORTED_BUSINESS_ROLES
    ):
        raise TenantAccessDenied("The authenticated user cannot access this business.")

    return BusinessContext(
        user_id=membership.user_id,
        business_id=membership.business_id,
        role=membership.role,
    )


def tenant_select(
    model,
    *,
    authenticated_user_id=None,
    business_id=None,
    required_roles=None,
    context=None,
):
    """Build a tenant-scoped SELECT from a verified, current business context."""
    table = getattr(model, "__table__", None)
    if table is None or "business_id" not in table.c:
        raise TypeError("Tenant-scoped models must expose a business_id column.")
    if context is None:
        context = load_business_context(authenticated_user_id)
    elif not isinstance(context, BusinessContext):
        raise TypeError("context must be a verified BusinessContext.")
    elif authenticated_user_id is not None and context.user_id != authenticated_user_id:
        raise TenantAccessDenied("The authenticated user cannot access this business.")

    if (business_id is not None and context.business_id != business_id) or (
        required_roles is not None and context.role not in required_roles
    ):
        raise TenantAccessDenied("The authenticated user cannot access this business.")

    return select(model).where(model.business_id == context.business_id)
