import re

from flask import Blueprint, g, jsonify, make_response, request
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import BadRequest

from app.api.decorators import require_business_permission
from app.api.responses import datetime_response_value, error_response
from app.api.schemas.business_location import (
    validate_business_location_create,
    validate_business_location_patch,
)
from app.api.schemas.common import RequestValidationError
from app.core.services.authorization import LOCATIONS_MANAGE, LOCATIONS_READ_ALL
from app.core.services.business_locations import (
    BusinessLocationPersistenceError,
    create_location_for_context,
    deactivate_location_for_context,
    get_location_for_context,
    list_locations_for_context,
    update_location_for_context,
)
from app.extensions import db

bp = Blueprint("business_locations", __name__, url_prefix="/api/v1/business")
_IF_MATCH_PATTERN = re.compile(r'^"location-v([1-9][0-9]*)"$')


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


def _parse_if_match():
    header = request.headers.get("If-Match")
    if header is None:
        return None, error_response(
            "precondition_required",
            "If-Match is required for location updates.",
            428,
        )
    match = _IF_MATCH_PATTERN.fullmatch(header.strip())
    if match is None:
        return None, error_response(
            "invalid_precondition",
            'If-Match must contain the location ETag, for example "location-v2".',
            400,
        )
    return int(match.group(1)), None


def _commit():
    try:
        db.session.commit()
    except SQLAlchemyError as error:
        db.session.rollback()
        raise BusinessLocationPersistenceError(
            "The location transaction could not be committed."
        ) from error


def _serialize_location(location):
    return {
        "id": location.id,
        "slug": location.slug,
        "name": location.name,
        "contact_name": location.contact_name,
        "email": location.email,
        "phone": location.phone,
        "address_line1": location.address_line1,
        "address_line2": location.address_line2,
        "city": location.city,
        "region": location.region,
        "postal_code": location.postal_code,
        "country_code": location.country_code,
        "timezone": location.timezone,
        "status": location.status,
        "is_default": location.is_default,
        "version": location.version,
        "created_at": datetime_response_value(location.created_at),
        "updated_at": datetime_response_value(location.updated_at),
    }


def _location_response(location, status=200):
    response = make_response(
        jsonify({"location": _serialize_location(location)}),
        status,
    )
    response.set_etag(f"location-v{location.version}")
    return response


@bp.post("/locations")
@require_business_permission(LOCATIONS_MANAGE)
def create_location():
    payload, error = _read_json_object()
    if error:
        return error
    try:
        values = validate_business_location_create(payload)
    except RequestValidationError as validation_error:
        return error_response(
            "validation_error",
            "Business location validation failed.",
            400,
            validation_error.errors,
        )

    location = create_location_for_context(g.business_context, **values)
    response = _location_response(location, 201)
    _commit()
    return response


@bp.get("/locations")
@require_business_permission(LOCATIONS_READ_ALL)
def list_locations():
    locations = list_locations_for_context(g.business_context)
    return jsonify(
        {"locations": [_serialize_location(location) for location in locations]}
    )


@bp.get("/locations/<string:location_id>")
@require_business_permission(LOCATIONS_READ_ALL)
def get_location(location_id):
    location = get_location_for_context(g.business_context, location_id)
    return _location_response(location)


@bp.patch("/locations/<string:location_id>")
@require_business_permission(LOCATIONS_MANAGE)
def patch_location(location_id):
    expected_version, error = _parse_if_match()
    if error:
        return error
    payload, error = _read_json_object()
    if error:
        return error
    try:
        values = validate_business_location_patch(payload)
    except RequestValidationError as validation_error:
        return error_response(
            "validation_error",
            "Business location validation failed.",
            400,
            validation_error.errors,
        )

    location = update_location_for_context(
        g.business_context,
        location_id,
        values,
        expected_version=expected_version,
    )
    response = _location_response(location)
    _commit()
    return response


@bp.delete("/locations/<string:location_id>")
@require_business_permission(LOCATIONS_MANAGE)
def delete_location(location_id):
    location = deactivate_location_for_context(g.business_context, location_id)
    response = _location_response(location)
    _commit()
    return response
