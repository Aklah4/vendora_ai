from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.models.business import Business
from app.core.models.user import User
from app.core.services.authentication import AuthenticationPersistenceError
from app.extensions import db


class TenantAccessDenied(PermissionError):
    """Raised when an authenticated user cannot access a requested tenant."""


def tenant_select(
    model,
    *,
    authenticated_user_id,
    business_id,
    required_roles=None,
):
    """Build a tenant-scoped SELECT after checking current membership and role."""
    table = getattr(model, "__table__", None)
    if table is None or "business_id" not in table.c:
        raise TypeError("Tenant-scoped models must expose a business_id column.")
    if not authenticated_user_id or not business_id:
        raise TenantAccessDenied("An authenticated user and business are required.")

    try:
        membership = db.session.execute(
            select(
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
        or membership.business_id != business_id
        or (required_roles is not None and membership.role not in required_roles)
    ):
        raise TenantAccessDenied("The authenticated user cannot access this business.")

    return select(model).where(model.business_id == business_id)
