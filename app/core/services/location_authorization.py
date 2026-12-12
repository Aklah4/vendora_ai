from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.models import BusinessLocation, UserLocationAccess
from app.core.services.authentication import AuthenticationPersistenceError
from app.core.services.authorization import (
    AuthorizationResourceNotFound,
    LOCATION_DATA_READ_ASSIGNED,
    authorize_business_permission,
)
from app.core.services.tenant_queries import BusinessContext
from app.extensions import db


def authorize_location(context, location_id, permission):
    """Return an active location only when tenant, role, and access checks pass."""
    if not isinstance(context, BusinessContext):
        raise TypeError("A verified BusinessContext is required.")

    try:
        location = db.session.scalar(
            select(BusinessLocation).where(
                BusinessLocation.id == location_id,
                BusinessLocation.business_id == context.business_id,
                BusinessLocation.status == "active",
            )
        )
        if location is None:
            raise AuthorizationResourceNotFound

        authorize_business_permission(context, permission)
        if context.role == "staff":
            if permission != LOCATION_DATA_READ_ASSIGNED:
                raise AuthorizationResourceNotFound
            has_access = db.session.scalar(
                select(UserLocationAccess.user_id).where(
                    UserLocationAccess.business_id == context.business_id,
                    UserLocationAccess.user_id == context.user_id,
                    UserLocationAccess.location_id == location.id,
                    UserLocationAccess.is_active.is_(True),
                )
            )
            if has_access is None:
                raise AuthorizationResourceNotFound
        return location
    except SQLAlchemyError:
        db.session.rollback()
        raise AuthenticationPersistenceError from None
