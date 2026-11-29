from sqlalchemy import select

from app.core.models.user import User
from app.extensions import db


class TenantAccessDenied(PermissionError):
    """Raised when an authenticated user cannot access a requested tenant."""


def tenant_select(model, *, authenticated_user_id, business_id):
    """Build a business-scoped SELECT after checking the active user's membership."""
    table = getattr(model, "__table__", None)
    if table is None or "business_id" not in table.c:
        raise TypeError("Tenant-scoped models must expose a business_id column.")
    if not authenticated_user_id or not business_id:
        raise TenantAccessDenied("An authenticated user and business are required.")

    membership = db.session.execute(
        select(User.business_id, User.status).where(User.id == authenticated_user_id)
    ).one_or_none()
    if (
        membership is None
        or membership.status != "active"
        or membership.business_id != business_id
    ):
        raise TenantAccessDenied("The authenticated user cannot access this business.")

    return select(model).where(model.business_id == business_id)
