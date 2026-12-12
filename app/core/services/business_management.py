from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from app.api.schemas.business import (
    validate_business_capabilities,
    validate_business_profile_patch,
    validate_business_settings_patch,
)
from app.core.models import Business, BusinessCapability, BusinessHours
from app.core.services.authorization import (
    BUSINESS_MANAGE,
    BUSINESS_READ,
    CAPABILITIES_MANAGE,
    CAPABILITIES_READ,
    AuthorizationResourceNotFound,
    authorize_business_permission,
)
from app.core.services.tenant_queries import BusinessContext, tenant_select
from app.extensions import db


class BusinessManagementPersistenceError(RuntimeError):
    """Raised when a business-management transaction cannot be persisted."""


class BusinessManagementStateError(RuntimeError):
    """Raised when required business-management state is missing or invalid."""


class BusinessCapabilityUnavailable(RuntimeError):
    """Raised when a business operation requires a capability not enabled."""

    def __init__(self, capability_key, state):
        self.capability_key = capability_key
        self.state = state
        super().__init__("The required business capability is not enabled.")


def _get_business(context, *, lock=False, read_lock=False):
    if not isinstance(context, BusinessContext):
        raise TypeError("A verified BusinessContext is required.")
    statement = select(Business).where(Business.id == context.business_id)
    if lock or read_lock:
        statement = statement.with_for_update(read=read_lock).execution_options(
            populate_existing=True
        )
    business = db.session.scalar(statement)
    if business is None:
        raise AuthorizationResourceNotFound
    return business


def get_business_profile(context):
    authorize_business_permission(context, BUSINESS_READ)
    try:
        return _get_business(context)
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "The business profile could not be retrieved."
        ) from error


def update_business_profile(context, values):
    authorize_business_permission(context, BUSINESS_MANAGE)
    values = validate_business_profile_patch(values)
    try:
        business = _get_business(context, lock=True)
        for field, value in values.items():
            setattr(business, field, value)
        db.session.flush()
        return business
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "The business profile could not be persisted."
        ) from error


def get_business_capabilities(context):
    authorize_business_permission(context, CAPABILITIES_READ)
    try:
        rows = db.session.scalars(
            tenant_select(BusinessCapability, context=context).order_by(
                BusinessCapability.capability_key
            )
        ).all()
        by_key = {row.capability_key: row for row in rows}
        if set(by_key) != {"products", "services"}:
            raise BusinessManagementStateError(
                "The business capability configuration is incomplete."
            )
        return by_key
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "Business capabilities could not be retrieved."
        ) from error


def update_business_capabilities(context, states):
    authorize_business_permission(context, CAPABILITIES_MANAGE)
    states = validate_business_capabilities(states)
    try:
        business = _get_business(context, lock=True)
        rows = db.session.scalars(
            tenant_select(BusinessCapability, context=context)
            .order_by(BusinessCapability.capability_key)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        by_key = {row.capability_key: row for row in rows}
        if set(by_key) != {"products", "services"}:
            raise BusinessManagementStateError(
                "The business capability configuration is incomplete."
            )

        for capability_key, state in states.items():
            row = by_key[capability_key]
            row.state = state
            row.updated_by_user_id = context.user_id

        if business.capabilities_configured_at is None:
            business.capabilities_configured_at = datetime.now(UTC)

        db.session.flush()
        return by_key
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "Business capabilities could not be persisted."
        ) from error


def require_enabled_capability(context, capability_key):
    """Guard a business operation after its caller has authorized the actor."""
    if not isinstance(context, BusinessContext):
        raise TypeError("A verified BusinessContext is required.")
    if capability_key not in {"products", "services"}:
        raise ValueError("Unsupported business capability.")

    try:
        row = db.session.scalar(
            tenant_select(BusinessCapability, context=context)
            .where(BusinessCapability.capability_key == capability_key)
            .execution_options(populate_existing=True)
        )
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "Business capability state could not be retrieved."
        ) from error

    state = row.state if row is not None else "pending"
    if state != "enabled":
        raise BusinessCapabilityUnavailable(capability_key, state)


def get_business_settings(context):
    authorize_business_permission(context, BUSINESS_READ)
    try:
        business = _get_business(context, read_lock=True)
        hours = db.session.scalars(
            tenant_select(BusinessHours, context=context).order_by(
                BusinessHours.day_of_week,
                BusinessHours.opening_time,
                BusinessHours.closing_time,
            )
        ).all()
        return business, hours
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "Business settings could not be retrieved."
        ) from error


def update_business_settings(context, values):
    authorize_business_permission(context, BUSINESS_MANAGE)
    values = validate_business_settings_patch(values)
    try:
        business = _get_business(context, lock=True)
        hours = values.get("business_hours")
        for field in ("timezone", "currency"):
            if field in values:
                setattr(business, field, values[field])

        if hours is not None:
            db.session.execute(
                delete(BusinessHours).where(
                    BusinessHours.business_id == context.business_id
                )
            )
            for day in hours:
                _insert_business_hours(context.business_id, day)

        db.session.flush()
        return business
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "Business settings could not be persisted."
        ) from error


def _insert_business_hours(business_id, day):
    if day["is_closed"]:
        db.session.add(
            BusinessHours(
                business_id=business_id,
                day_of_week=day["day_of_week"],
                is_closed=True,
                opening_time=None,
                closing_time=None,
            )
        )
        return

    for opening_time, closing_time in day["intervals"]:
        db.session.add(
            BusinessHours(
                business_id=business_id,
                day_of_week=day["day_of_week"],
                is_closed=False,
                opening_time=opening_time,
                closing_time=closing_time,
            )
        )
