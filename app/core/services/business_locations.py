from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm.exc import StaleDataError

from app.api.schemas.business_location import (
    validate_business_location_create,
    validate_business_location_patch,
)
from app.core.location_slugs import normalize_location_slug
from app.core.models import Business, BusinessLocation
from app.core.services.authorization import (
    LOCATIONS_MANAGE,
    LOCATIONS_READ_ALL,
    AuthorizationResourceNotFound,
    authorize_business_permission,
)
from app.core.services.tenant_queries import BusinessContext, tenant_select
from app.extensions import db


class BusinessLocationNotFoundError(LookupError):
    """Raised when a location or its business does not exist."""


class BusinessLocationInactiveError(ValueError):
    """Raised when an inactive location is selected as the business default."""


class BusinessLocationConflictError(RuntimeError):
    """Raised when a concurrent location change violates a database constraint."""


class BusinessLocationPersistenceError(RuntimeError):
    """Raised when a location transaction cannot be persisted."""


class BusinessLocationVersionConflictError(RuntimeError):
    """Raised when a location update uses a stale version."""


def _lock_business(business_id):
    return db.session.scalar(
        select(Business)
        .where(Business.id == business_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def list_locations_for_context(context):
    authorize_business_permission(context, LOCATIONS_READ_ALL)
    try:
        return db.session.scalars(
            tenant_select(BusinessLocation, context=context)
            .where(BusinessLocation.status == "active")
            .order_by(BusinessLocation.name, BusinessLocation.id)
        ).all()
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "Business locations could not be retrieved."
        ) from error


def get_location_for_context(context, location_id):
    authorize_business_permission(context, LOCATIONS_READ_ALL)
    try:
        location = db.session.scalar(
            tenant_select(BusinessLocation, context=context).where(
                BusinessLocation.id == location_id,
                BusinessLocation.status == "active",
            )
        )
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "The business location could not be retrieved."
        ) from error
    if location is None:
        raise AuthorizationResourceNotFound
    return location


def create_location_for_context(context, **values):
    authorize_business_permission(context, LOCATIONS_MANAGE)
    values = validate_business_location_create(values)
    return create_business_location(
        business_id=context.business_id,
        **values,
    )


def update_location_for_context(
    context,
    location_id,
    values,
    *,
    expected_version,
):
    authorize_business_permission(context, LOCATIONS_MANAGE)
    if not isinstance(context, BusinessContext):
        raise TypeError("A verified BusinessContext is required.")
    values = validate_business_location_patch(values)

    try:
        business = _lock_business(context.business_id)
        if business is None:
            raise AuthorizationResourceNotFound
        location = db.session.scalar(
            tenant_select(BusinessLocation, context=context)
            .where(
                BusinessLocation.id == location_id,
                BusinessLocation.status == "active",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if location is None:
            raise AuthorizationResourceNotFound
        if location.version != expected_version:
            raise BusinessLocationVersionConflictError

        updates = dict(values)
        is_default = updates.pop("is_default", None)
        for field, value in updates.items():
            setattr(location, field, value)
        if is_default is True:
            location = set_default_business_location(
                business_id=context.business_id,
                location_id=location_id,
            )
        elif is_default is False:
            location.is_default = False

        db.session.flush()
        return location
    except (IntegrityError, StaleDataError) as error:
        db.session.rollback()
        raise BusinessLocationConflictError(
            "The location changed concurrently; retry the operation."
        ) from error
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "The location could not be updated."
        ) from error


def deactivate_location_for_context(context, location_id):
    authorize_business_permission(context, LOCATIONS_MANAGE)
    if not isinstance(context, BusinessContext):
        raise TypeError("A verified BusinessContext is required.")
    try:
        location = db.session.scalar(
            tenant_select(BusinessLocation, context=context).where(
                BusinessLocation.id == location_id,
                BusinessLocation.status == "active",
            )
        )
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "The business location could not be retrieved."
        ) from error
    if location is None:
        raise AuthorizationResourceNotFound
    return deactivate_business_location(
        business_id=context.business_id,
        location_id=location_id,
    )


def create_business_location(
    *,
    business_id,
    slug,
    name,
    timezone=None,
    status="active",
    **location_fields,
):
    """Create a location; the caller owns the surrounding transaction."""
    slug = normalize_location_slug(slug)
    try:
        business = _lock_business(business_id)
        if business is None:
            raise BusinessLocationNotFoundError("Business does not exist.")

        has_active_default = db.session.scalar(
            select(BusinessLocation.id)
            .where(
                BusinessLocation.business_id == business_id,
                BusinessLocation.status == "active",
                BusinessLocation.is_default.is_(True),
            )
            .limit(1)
        )
        location = BusinessLocation(
            business_id=business_id,
            slug=slug,
            name=name,
            timezone=timezone or business.timezone,
            status=status,
            is_default=status == "active" and has_active_default is None,
            **location_fields,
        )
        db.session.add(location)
        db.session.flush()
        return location
    except (IntegrityError, StaleDataError) as error:
        db.session.rollback()
        raise BusinessLocationConflictError(
            "The location conflicts with a concurrent or existing change."
        ) from error
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "The location could not be persisted."
        ) from error


def set_default_business_location(*, business_id, location_id):
    """Set the active default location atomically; the caller commits."""
    try:
        business = _lock_business(business_id)
        if business is None:
            raise BusinessLocationNotFoundError("Business does not exist.")

        location = db.session.scalar(
            select(BusinessLocation)
            .where(
                BusinessLocation.business_id == business_id,
                BusinessLocation.id == location_id,
            )
            .execution_options(populate_existing=True)
        )
        if location is None:
            raise BusinessLocationNotFoundError("Location does not exist.")
        if location.status != "active":
            raise BusinessLocationInactiveError(
                "Only an active location can be the business default."
            )
        if location.is_default:
            return location

        current_default = db.session.scalar(
            select(BusinessLocation)
            .where(
                BusinessLocation.business_id == business_id,
                BusinessLocation.status == "active",
                BusinessLocation.is_default.is_(True),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if current_default is not None:
            current_default.is_default = False
            db.session.flush()

        location.is_default = True
        db.session.flush()
        return location
    except (IntegrityError, StaleDataError) as error:
        db.session.rollback()
        raise BusinessLocationConflictError(
            "The default location changed concurrently; retry the operation."
        ) from error
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "The default location could not be persisted."
        ) from error


def deactivate_business_location(*, business_id, location_id):
    """Deactivate a location without deleting its assignments or history."""
    try:
        business = _lock_business(business_id)
        if business is None:
            raise BusinessLocationNotFoundError("Business does not exist.")

        location = db.session.scalar(
            select(BusinessLocation)
            .where(
                BusinessLocation.business_id == business_id,
                BusinessLocation.id == location_id,
            )
            .execution_options(populate_existing=True)
        )
        if location is None:
            raise BusinessLocationNotFoundError("Location does not exist.")
        if location.status == "inactive":
            return location

        location.is_default = False
        location.status = "inactive"
        db.session.flush()
        return location
    except (IntegrityError, StaleDataError) as error:
        db.session.rollback()
        raise BusinessLocationConflictError(
            "The location changed concurrently; retry the operation."
        ) from error
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "The location could not be deactivated."
        ) from error
