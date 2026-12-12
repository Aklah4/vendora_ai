import re

from app.api.schemas.common import (
    RequestValidationError,
    validate_email,
    validate_optional_text,
    validate_timezone,
)
from app.core.location_slugs import normalize_location_slug

_CREATE_FIELDS = frozenset(
    {
        "slug",
        "name",
        "contact_name",
        "email",
        "phone",
        "address_line1",
        "address_line2",
        "city",
        "region",
        "postal_code",
        "country_code",
        "timezone",
    }
)
_PATCH_FIELDS = _CREATE_FIELDS | {"is_default"}
_TEXT_LIMITS = {
    "contact_name": 150,
    "phone": 30,
    "address_line1": 255,
    "address_line2": 255,
    "city": 100,
    "region": 100,
    "postal_code": 30,
}


def _validate_location_payload(payload, *, create):
    errors = {}
    allowed_fields = _CREATE_FIELDS if create else _PATCH_FIELDS
    if set(payload).difference(allowed_fields):
        errors["request"] = "Unexpected fields are not allowed."
    if not payload:
        errors["request"] = "At least one field must be provided."

    values = {}
    for field, max_length in _TEXT_LIMITS.items():
        if field in payload:
            values[field] = validate_optional_text(
                payload,
                field,
                max_length,
                errors,
            )

    for field, required in (("name", create), ("slug", create)):
        if field not in payload:
            if required:
                errors[field] = "This field is required."
            continue
        value = payload[field]
        if not isinstance(value, str):
            errors[field] = "Must be a string."
        else:
            normalized = value.strip()
            if not normalized:
                errors[field] = "Must not be empty."
            elif field == "name" and len(normalized) > 150:
                errors[field] = "Must be at most 150 characters."
            else:
                values[field] = normalized

    if "slug" in values:
        try:
            values["slug"] = normalize_location_slug(values["slug"])
        except ValueError as error:
            errors["slug"] = str(error)
        if len(values["slug"]) > 180:
            errors["slug"] = "Must be at most 180 characters."

    for field in ("email",):
        if field in payload:
            if payload[field] is None:
                values[field] = None
            else:
                values[field] = validate_email(payload[field], field, errors)

    if "timezone" in payload:
        values["timezone"] = validate_timezone(
            payload["timezone"],
            "timezone",
            errors,
        )

    if "country_code" in payload:
        value = payload["country_code"]
        if value is None:
            values["country_code"] = None
        elif not isinstance(value, str):
            errors["country_code"] = "Must be a two-letter string or null."
        elif re.fullmatch(r"[A-Za-z]{2}", value.strip()) is None:
            errors["country_code"] = "Must be a two-letter country code."
        else:
            values["country_code"] = value.strip().upper()

    if "is_default" in payload:
        if not isinstance(payload["is_default"], bool):
            errors["is_default"] = "Must be a boolean."
        else:
            values["is_default"] = payload["is_default"]

    if errors:
        raise RequestValidationError(errors)
    return values


def validate_business_location_create(payload):
    return _validate_location_payload(payload, create=True)


def validate_business_location_patch(payload):
    return _validate_location_payload(payload, create=False)
