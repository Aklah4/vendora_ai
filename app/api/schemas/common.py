import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
    r"(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
)

SUPPORTED_CURRENCIES = frozenset({"CAD", "EUR", "USD"})


class RequestValidationError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("Request validation failed.")


def validate_email(value, field, errors):
    if not isinstance(value, str):
        errors[field] = "Must be a string."
        return None

    normalized = value.strip().lower()
    if not normalized:
        errors[field] = "Must not be empty."
    elif len(normalized) > 255:
        errors[field] = "Must be at most 255 characters."
    elif _EMAIL_PATTERN.fullmatch(normalized) is None:
        errors[field] = "Must be a valid email address."
    return normalized


def validate_timezone(value, field, errors):
    if not isinstance(value, str):
        errors[field] = "Must be a string."
        return None

    normalized = value.strip()
    if not normalized:
        errors[field] = "Must not be empty."
        return normalized

    try:
        ZoneInfo(normalized)
    except (ValueError, ZoneInfoNotFoundError):
        errors[field] = "Must be a valid IANA timezone."
    return normalized


def validate_currency(value, field, errors):
    if not isinstance(value, str):
        errors[field] = "Must be a string."
        return None

    normalized = value.strip().upper()
    if normalized not in SUPPORTED_CURRENCIES:
        errors[field] = "Must be a supported ISO 4217 currency code."
    return normalized


def validate_website(value, field, errors):
    if not isinstance(value, str):
        errors[field] = "Must be a string."
        return None

    normalized = value.strip()
    if not normalized:
        errors[field] = "Must not be empty."
        return normalized
    if len(normalized) > 255:
        errors[field] = "Must be at most 255 characters."
        return normalized

    try:
        parts = urlsplit(normalized)
        valid = (
            parts.scheme in {"http", "https"}
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
        )
    except ValueError:
        valid = False
    if not valid:
        errors[field] = "Must be an HTTP or HTTPS URL."
    return normalized


def validate_optional_text(payload, field, max_length, errors):
    if field not in payload:
        return None

    value = payload[field]
    if value is None:
        return None
    if not isinstance(value, str):
        errors[field] = "Must be a string or null."
        return None

    normalized = value.strip()
    if not normalized:
        errors[field] = "Must not be empty; use null to clear this field."
    elif len(normalized) > max_length:
        errors[field] = f"Must be at most {max_length} characters."
    return normalized
