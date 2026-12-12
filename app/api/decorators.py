from functools import wraps

from flask import g
from flask_jwt_extended import get_jwt_identity, jwt_required

from app.core.services.authorization import (
    LOCATION_SCOPED_PERMISSIONS,
    PermissionDeniedError,
    authorize_business_permission,
)
from app.core.services.location_authorization import authorize_location
from app.core.services.tenant_queries import load_business_context


def require_business_permission(permission):
    """Protect a handler with a current business-role permission."""

    def decorator(view_function):
        @wraps(view_function)
        def wrapped(*args, **kwargs):
            if (
                isinstance(permission, str)
                and permission in LOCATION_SCOPED_PERMISSIONS
            ):
                raise PermissionDeniedError
            context = load_business_context(get_jwt_identity())
            authorize_business_permission(context, permission)
            g.business_context = context
            return view_function(*args, **kwargs)

        return jwt_required()(wrapped)

    return decorator


def require_location_permission(permission, *, location_id_kw="location_id"):
    """Protect a handler with tenant, active-location, and access checks."""

    def decorator(view_function):
        @wraps(view_function)
        def wrapped(*args, **kwargs):
            location_id = kwargs.get(location_id_kw)
            if location_id is None:
                raise TypeError(
                    f"The route must provide a {location_id_kw!r} keyword argument."
                )
            context = load_business_context(get_jwt_identity())
            location = authorize_location(context, location_id, permission)
            g.business_context = context
            g.authorized_location = location
            return view_function(*args, **kwargs)

        return jwt_required()(wrapped)

    return decorator
