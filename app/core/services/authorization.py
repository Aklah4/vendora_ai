from types import MappingProxyType

from app.core.services.tenant_queries import BusinessContext

BUSINESS_READ = "business.read"
BUSINESS_MANAGE = "business.manage"
CAPABILITIES_READ = "capabilities.read"
CAPABILITIES_MANAGE = "capabilities.manage"
LOCATIONS_READ_ALL = "locations.read_all"
LOCATIONS_MANAGE = "locations.manage"
LOCATION_ACCESS_MANAGE = "location_access.manage"
LOCATION_DATA_READ_ASSIGNED = "location.data.read_assigned"
LOCATION_SCOPED_PERMISSIONS = frozenset({LOCATION_DATA_READ_ASSIGNED})

ALL_PERMISSIONS = frozenset(
    {
        BUSINESS_READ,
        BUSINESS_MANAGE,
        CAPABILITIES_READ,
        CAPABILITIES_MANAGE,
        LOCATIONS_READ_ALL,
        LOCATIONS_MANAGE,
        LOCATION_ACCESS_MANAGE,
        LOCATION_DATA_READ_ASSIGNED,
    }
)

ROLE_PERMISSIONS = MappingProxyType(
    {
        "owner": ALL_PERMISSIONS,
        "admin": frozenset(
            {
                BUSINESS_READ,
                CAPABILITIES_READ,
                LOCATIONS_READ_ALL,
                LOCATIONS_MANAGE,
                LOCATION_ACCESS_MANAGE,
            }
        ),
        "staff": frozenset({LOCATION_DATA_READ_ASSIGNED}),
    }
)


class PermissionDeniedError(PermissionError):
    """Raised when a current business role lacks a requested permission."""


class AuthorizationResourceNotFound(LookupError):
    """Raised when a tenant-scoped resource is missing or not accessible."""


class AuthorizationPersistenceError(RuntimeError):
    """Raised when authorization changes cannot be persisted."""


def authorize_business_permission(context, permission):
    """Require a permission granted by the explicit role map."""
    if not isinstance(context, BusinessContext):
        raise TypeError("A verified BusinessContext is required.")
    if not isinstance(permission, str) or permission not in ALL_PERMISSIONS:
        raise PermissionDeniedError
    if not isinstance(context.role, str):
        raise PermissionDeniedError
    permissions = ROLE_PERMISSIONS.get(context.role)
    if permissions is None or permission not in permissions:
        raise PermissionDeniedError
