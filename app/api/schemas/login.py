from dataclasses import dataclass

_ALLOWED_FIELDS = frozenset({"email", "password"})


@dataclass(frozen=True)
class LoginCredentials:
    email: str
    password: str


class LoginValidationError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("Login request validation failed.")


def validate_login_payload(payload):
    errors = {}
    if set(payload).difference(_ALLOWED_FIELDS):
        errors["request"] = "Unexpected fields are not allowed."

    email = None
    if "email" not in payload:
        errors["email"] = "This field is required."
    elif not isinstance(payload["email"], str):
        errors["email"] = "Must be a string."
    else:
        email = payload["email"].strip().lower()
        if not email:
            errors["email"] = "Must not be empty."

    password = None
    if "password" not in payload:
        errors["password"] = "This field is required."
    elif not isinstance(payload["password"], str):
        errors["password"] = "Must be a string."
    else:
        password = payload["password"]
        if not password:
            errors["password"] = "Must not be empty."

    if errors:
        raise LoginValidationError(errors)

    assert email is not None
    assert password is not None
    return LoginCredentials(email=email, password=password)
