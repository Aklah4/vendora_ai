from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.models import (
    Business,
    BusinessLocation,
    LocationAccessEvent,
    User,
    UserLocationAccess,
)
from app.core.services.authorization import (
    AuthorizationPersistenceError,
    AuthorizationResourceNotFound,
    LOCATION_ACCESS_MANAGE,
    authorize_business_permission,
)
from app.core.services.tenant_queries import BusinessContext
from app.extensions import db


def _set_location_access(context, subject_user_id, location_id, *, active):
    if not isinstance(context, BusinessContext):
        raise TypeError("A verified BusinessContext is required.")
    authorize_business_permission(context, LOCATION_ACCESS_MANAGE)

    try:
        # Shared order: business, subject user, location, access row.
        business = db.session.scalar(
            select(Business).where(Business.id == context.business_id).with_for_update()
        )
        if business is None:
            raise AuthorizationResourceNotFound
        subject = db.session.scalar(
            select(User)
            .where(
                User.id == subject_user_id,
                User.business_id == context.business_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        location = db.session.scalar(
            select(BusinessLocation)
            .where(
                BusinessLocation.id == location_id,
                BusinessLocation.business_id == context.business_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            subject is None
            or location is None
            or (active and (subject.status != "active" or subject.role != "staff"))
            or (active and location.status != "active")
        ):
            raise AuthorizationResourceNotFound

        access = db.session.scalar(
            select(UserLocationAccess)
            .where(
                UserLocationAccess.business_id == context.business_id,
                UserLocationAccess.user_id == subject_user_id,
                UserLocationAccess.location_id == location_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if active:
            if access is None:
                access = UserLocationAccess(
                    business_id=context.business_id,
                    user_id=subject_user_id,
                    location_id=location_id,
                    is_active=True,
                )
                db.session.add(access)
            elif access.is_active:
                return False
            else:
                access.is_active = True
            action = "granted"
        else:
            if access is None or not access.is_active:
                return False
            access.is_active = False
            action = "revoked"

        db.session.add(
            LocationAccessEvent(
                business_id=context.business_id,
                location_id=location_id,
                subject_user_id=subject_user_id,
                actor_user_id=context.user_id,
                action=action,
            )
        )
        db.session.flush()
        return True
    except AuthorizationResourceNotFound:
        db.session.rollback()
        raise
    except IntegrityError as error:
        db.session.rollback()
        raise AuthorizationPersistenceError(
            "Location access violates a database integrity constraint."
        ) from error
    except SQLAlchemyError as error:
        db.session.rollback()
        raise AuthorizationPersistenceError from error


def grant_user_location_access(context, subject_user_id, location_id):
    """Grant access and audit the change; the caller owns the transaction."""
    return _set_location_access(
        context,
        subject_user_id,
        location_id,
        active=True,
    )


def revoke_user_location_access(context, subject_user_id, location_id):
    """Revoke and audit access; the caller owns the transaction."""
    return _set_location_access(
        context,
        subject_user_id,
        location_id,
        active=False,
    )
