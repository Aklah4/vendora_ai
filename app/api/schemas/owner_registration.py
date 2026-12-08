import re
from dataclasses import dataclass

_EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
    r"(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
)

_ALLOWED_FIELDS = frozenset(
    {"business_name", "first_name", "last_name", "email", "password"}
)


@dataclass(frozen=True)
class OwnerRegistrationData:
    business_name: str
    first_name: str
    last_name: str
    email: str
    password: str


class RegistrationValidationError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("Registration request validation failed.")


def _trimmed_string(payload, field, max_length, errors):
    if field not in payload:
        return None

    value = payload[field]
    if not isinstance(value, str):
        errors[field] = "Must be a string."
        return None

    value = value.strip()
    if not value:
        errors[field] = "Must not be empty."
    elif len(value) > max_length:
        errors[field] = f"Must be at most {max_length} characters."
    return value


def validate_owner_registration(payload):
    errors = {}
    unexpected_fields = set(payload).difference(_ALLOWED_FIELDS)
    if unexpected_fields:
        errors["request"] = "Unexpected fields are not allowed."

    business_name = _trimmed_string(payload, "business_name", 150, errors)
    first_name = _trimmed_string(payload, "first_name", 100, errors)
    last_name = _trimmed_string(payload, "last_name", 100, errors)

    email = None
    if "email" in payload:
        raw_email = payload["email"]
        if not isinstance(raw_email, str):
            errors["email"] = "Must be a string."
        else:
            email = raw_email.strip().lower()
            if not email:
                errors["email"] = "Must not be empty."
            elif len(email) > 255:
                errors["email"] = "Must be at most 255 characters."
            elif _EMAIL_PATTERN.fullmatch(email) is None:
                errors["email"] = "Must be a valid email address."

    password = None
    if "password" in payload:
        raw_password = payload["password"]
        if not isinstance(raw_password, str):
            errors["password"] = "Must be a string."
        elif len(raw_password) < 12:
            errors["password"] = "Must be at least 12 characters."
        else:
            password = raw_password
            try:
                password_bytes = raw_password.encode("utf-8")
            except UnicodeEncodeError:
                errors["password"] = "Must contain valid UTF-8 text."
            else:
                if len(password_bytes) > 72:
                    errors["password"] = "Must be no more than 72 UTF-8 bytes."

    for field in _ALLOWED_FIELDS:
        if field not in payload:
            errors[field] = "This field is required."

    if errors:
        raise RegistrationValidationError(errors)

    assert business_name is not None
    assert first_name is not None
    assert last_name is not None
    assert email is not None
    assert password is not None
    return OwnerRegistrationData(
        business_name=business_name,
        first_name=first_name,
        last_name=last_name,
        email=email,
        password=password,
    )
