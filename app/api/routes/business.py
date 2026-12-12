from collections import defaultdict

from flask import Blueprint, g, jsonify, request
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import BadRequest

from app.api.decorators import require_business_permission
from app.api.responses import datetime_response_value, error_response
from app.api.schemas.business import (
    validate_business_capabilities,
    validate_business_profile_patch,
)
from app.api.schemas.common import RequestValidationError
from app.core.services.authorization import (
    BUSINESS_MANAGE,
    BUSINESS_READ,
    CAPABILITIES_MANAGE,
    CAPABILITIES_READ,
)
from app.core.services.business_management import (
    BusinessManagementPersistenceError,
    get_business_capabilities,
    get_business_profile,
    get_business_settings,
    update_business_capabilities,
    update_business_profile,
    update_business_settings,
)
from app.extensions import db

bp = Blueprint("business", __name__, url_prefix="/api/v1/business")


def _read_json_object():
    if not request.is_json:
        return None, error_response(
            "invalid_content_type",
            "Content-Type must be application/json.",
            415,
        )
    try:
        payload = request.get_json()
    except BadRequest:
        return None, error_response(
            "invalid_json",
            "Request body must contain a valid JSON object.",
            400,
        )
    if not isinstance(payload, dict):
        return None, error_response(
            "invalid_json",
            "Request body must contain a valid JSON object.",
            400,
        )
    return payload, None


def _commit():
    try:
        db.session.commit()
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessManagementPersistenceError(
            "The business-management transaction could not be committed."
        ) from error


def _serialize_business(business):
    return {
        "id": business.id,
        "name": business.name,
        "slug": business.slug,
        "description": business.description,
        "email": business.email,
        "phone": business.phone,
        "website": business.website,
        "mailing_address_line1": business.mailing_address_line1,
        "mailing_address_line2": business.mailing_address_line2,
        "mailing_city": business.mailing_city,
        "mailing_region": business.mailing_region,
        "mailing_postal_code": business.mailing_postal_code,
        "mailing_country_code": business.mailing_country_code,
        "timezone": business.timezone,
        "currency": business.currency,
        "status": business.status,
        "capabilities_configured_at": (
            datetime_response_value(business.capabilities_configured_at)
            if business.capabilities_configured_at
            else None
        ),
        "created_at": datetime_response_value(business.created_at),
        "updated_at": datetime_response_value(business.updated_at),
    }


def _serialize_capabilities(rows):
    return {
        key: {
            "state": row.state,
            "updated_at": datetime_response_value(row.updated_at),
        }
        for key, row in sorted(rows.items())
    }


def _serialize_hours(rows):
    grouped = defaultdict(list)
    closed_days = set()
    for row in rows:
        if row.is_closed:
            closed_days.add(row.day_of_week)
        else:
            grouped[row.day_of_week].append(
                {
                    "opens": _serialize_time(row.opening_time),
                    "closes": _serialize_time(row.closing_time),
                }
            )

    days = []
    for day in sorted(set(grouped) | closed_days):
        days.append(
            {
                "day_of_week": day,
                "is_closed": day in closed_days,
                "intervals": grouped[day],
            }
        )
    return {"complete": len(days) == 7, "days": days}


def _serialize_time(value):
    if value.second or value.microsecond:
        return value.isoformat()
    return value.isoformat(timespec="minutes")


def _serialize_settings(business, hours):
    return {
        "timezone": business.timezone,
        "currency": business.currency,
        "business_hours": _serialize_hours(hours),
    }


@bp.get("")
@require_business_permission(BUSINESS_READ)
def get_business():
    business = get_business_profile(g.business_context)
    return jsonify({"business": _serialize_business(business)})


@bp.patch("")
@require_business_permission(BUSINESS_MANAGE)
def patch_business():
    payload, error = _read_json_object()
    if error:
        return error
    try:
        values = validate_business_profile_patch(payload)
    except RequestValidationError as validation_error:
        return error_response(
            "validation_error",
            "Business profile validation failed.",
            400,
            validation_error.errors,
        )

    business = update_business_profile(g.business_context, values)
    response_body = {"business": _serialize_business(business)}
    _commit()
    return jsonify(response_body)


@bp.get("/capabilities")
@require_business_permission(CAPABILITIES_READ)
def get_capabilities():
    capabilities = get_business_capabilities(g.business_context)
    return jsonify({"capabilities": _serialize_capabilities(capabilities)})


@bp.put("/capabilities")
@require_business_permission(CAPABILITIES_MANAGE)
def put_capabilities():
    payload, error = _read_json_object()
    if error:
        return error
    try:
        values = validate_business_capabilities(payload)
    except RequestValidationError as validation_error:
        return error_response(
            "validation_error",
            "Capability configuration is invalid.",
            400,
            validation_error.errors,
        )

    capabilities = update_business_capabilities(g.business_context, values)
    business = get_business_profile(g.business_context)
    response_body = {
        "capabilities": _serialize_capabilities(capabilities),
        "capabilities_configured_at": (
            datetime_response_value(business.capabilities_configured_at)
            if business.capabilities_configured_at
            else None
        ),
    }
    _commit()
    return jsonify(response_body)


@bp.get("/settings")
@require_business_permission(BUSINESS_READ)
def get_settings():
    business, hours = get_business_settings(g.business_context)
    return jsonify({"settings": _serialize_settings(business, hours)})


@bp.patch("/settings")
@require_business_permission(BUSINESS_MANAGE)
def patch_settings():
    payload, error = _read_json_object()
    if error:
        return error
    try:
        update_business_settings(g.business_context, payload)
    except RequestValidationError as validation_error:
        return error_response(
            "validation_error",
            "Business settings validation failed.",
            400,
            validation_error.errors,
        )
    business, hours = get_business_settings(g.business_context)
    response_body = {"settings": _serialize_settings(business, hours)}
    _commit()
    return jsonify(response_body)
