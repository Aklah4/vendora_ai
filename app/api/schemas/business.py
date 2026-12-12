import re
from datetime import time

from app.api.schemas.common import (
    RequestValidationError,
    validate_currency,
    validate_email,
    validate_optional_text,
    validate_timezone,
    validate_website,
)

_PROFILE_LIMITS = {
    "description": 5000,
    "phone": 30,
    "mailing_address_line1": 255,
    "mailing_address_line2": 255,
    "mailing_city": 100,
    "mailing_region": 100,
    "mailing_postal_code": 30,
}
_PROFILE_FIELDS = frozenset(
    {
        "name",
        "description",
        "email",
        "phone",
        "website",
        "mailing_address_line1",
        "mailing_address_line2",
        "mailing_city",
        "mailing_region",
        "mailing_postal_code",
        "mailing_country_code",
    }
)
_CAPABILITY_FIELDS = frozenset({"products", "services"})
_SETTINGS_FIELDS = frozenset({"timezone", "currency", "business_hours"})
_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{1,6})?)?$")


def validate_business_profile_patch(payload):
    errors = {}
    unexpected = set(payload).difference(_PROFILE_FIELDS)
    if unexpected:
        errors["request"] = "Unexpected fields are not allowed."
    if not payload:
        errors["request"] = "At least one field must be provided."

    values = {}
    for field, max_length in _PROFILE_LIMITS.items():
        if field in payload:
            values[field] = validate_optional_text(
                payload,
                field,
                max_length,
                errors,
            )

    if "name" in payload:
        value = payload["name"]
        if not isinstance(value, str):
            errors["name"] = "Must be a string."
        else:
            name = value.strip()
            if not name:
                errors["name"] = "Must not be empty."
            elif len(name) > 150:
                errors["name"] = "Must be at most 150 characters."
            else:
                values["name"] = name

    if "email" in payload:
        if payload["email"] is None:
            values["email"] = None
        else:
            values["email"] = validate_email(payload["email"], "email", errors)

    if "website" in payload:
        if payload["website"] is None:
            values["website"] = None
        else:
            values["website"] = validate_website(
                payload["website"],
                "website",
                errors,
            )

    if "mailing_country_code" in payload:
        value = payload["mailing_country_code"]
        if value is None:
            values["mailing_country_code"] = None
        elif not isinstance(value, str):
            errors["mailing_country_code"] = "Must be a two-letter string or null."
        elif re.fullmatch(r"[A-Za-z]{2}", value.strip()) is None:
            errors["mailing_country_code"] = "Must be a two-letter country code."
        else:
            values["mailing_country_code"] = value.strip().upper()

    if errors:
        raise RequestValidationError(errors)
    return values


def validate_business_capabilities(payload):
    if not isinstance(payload, dict):
        raise RequestValidationError({"request": "Must be an object."})
    errors = {}
    unexpected = set(payload).difference(_CAPABILITY_FIELDS)
    if unexpected:
        errors["request"] = "Unexpected fields are not allowed."

    values = {}
    for capability in sorted(_CAPABILITY_FIELDS):
        if capability not in payload:
            errors[capability] = "This field is required."
            continue
        value = payload[capability]
        if not isinstance(value, str) or value not in {"enabled", "disabled"}:
            errors[capability] = "Must be 'enabled' or 'disabled'."
        else:
            values[capability] = value

    if errors:
        raise RequestValidationError(errors)
    return values


def _parse_time(value, field, errors):
    if not isinstance(value, str) or _TIME_PATTERN.fullmatch(value) is None:
        errors[field] = "Must use 24-hour HH:MM or HH:MM:SS format."
        return None
    try:
        return time.fromisoformat(value)
    except ValueError:
        errors[field] = "Must be a valid time."
        return None


def _validate_business_hours(value, errors):
    if not isinstance(value, list) or len(value) != 7:
        errors["business_hours"] = "Must contain all seven weekdays."
        return None

    days = {}
    for index, day in enumerate(value):
        field = f"business_hours[{index}]"
        if not isinstance(day, dict):
            errors[field] = "Must be an object."
            continue

        unexpected = set(day).difference({"day_of_week", "is_closed", "intervals"})
        if unexpected:
            errors[field] = "Unexpected fields are not allowed."
            continue

        day_number = day.get("day_of_week")
        if (
            not isinstance(day_number, int)
            or isinstance(day_number, bool)
            or day_number not in range(7)
        ):
            errors[f"{field}.day_of_week"] = "Must be an integer from 0 through 6."
            continue
        if day_number in days:
            errors[f"{field}.day_of_week"] = "Each weekday must appear once."
            continue

        is_closed = day.get("is_closed")
        if not isinstance(is_closed, bool):
            errors[f"{field}.is_closed"] = "Must be a boolean."
            continue

        intervals = day.get("intervals")
        if not isinstance(intervals, list):
            errors[f"{field}.intervals"] = "Must be a list."
            continue
        if is_closed and intervals:
            errors[f"{field}.intervals"] = "Closed days cannot have intervals."
            continue
        if not is_closed and not intervals:
            errors[f"{field}.intervals"] = "Open days must have at least one interval."
            continue

        parsed_intervals = []
        interval_error = False
        for interval_index, interval in enumerate(intervals):
            interval_field = f"{field}.intervals[{interval_index}]"
            if not isinstance(interval, dict):
                errors[interval_field] = "Must be an object."
                interval_error = True
                continue
            if set(interval) != {"opens", "closes"}:
                errors[interval_field] = "Must contain only opens and closes."
                interval_error = True
                continue

            opens = _parse_time(
                interval["opens"],
                f"{interval_field}.opens",
                errors,
            )
            closes = _parse_time(
                interval["closes"],
                f"{interval_field}.closes",
                errors,
            )
            if opens is None or closes is None:
                interval_error = True
                continue
            if opens >= closes:
                errors[interval_field] = (
                    "Opening time must be earlier than closing time; "
                    "overnight intervals are not supported."
                )
                interval_error = True
                continue
            parsed_intervals.append((opens, closes))

        if interval_error:
            continue

        parsed_intervals.sort()
        if any(
            current[0] < previous[1]
            for previous, current in zip(parsed_intervals, parsed_intervals[1:])
        ):
            errors[f"{field}.intervals"] = "Intervals must not overlap."
            continue

        days[day_number] = {
            "day_of_week": day_number,
            "is_closed": is_closed,
            "intervals": tuple(parsed_intervals),
        }

    if set(days) != set(range(7)):
        errors.setdefault(
            "business_hours",
            "Each weekday from 0 through 6 must appear exactly once.",
        )
    if errors:
        return None
    return tuple(days[day] for day in range(7))


def validate_business_settings_patch(payload):
    if not isinstance(payload, dict):
        raise RequestValidationError({"request": "Must be an object."})
    errors = {}
    unexpected = set(payload).difference(_SETTINGS_FIELDS)
    if unexpected:
        errors["request"] = "Unexpected fields are not allowed."
    if not payload:
        errors["request"] = "At least one setting must be provided."

    values = {}
    if "timezone" in payload:
        values["timezone"] = validate_timezone(
            payload["timezone"],
            "timezone",
            errors,
        )
    if "currency" in payload:
        values["currency"] = validate_currency(
            payload["currency"],
            "currency",
            errors,
        )
    if "business_hours" in payload:
        values["business_hours"] = _validate_business_hours(
            payload["business_hours"],
            errors,
        )

    if errors:
        raise RequestValidationError(errors)
    return values
