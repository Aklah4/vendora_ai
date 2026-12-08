import uuid

from flask import jsonify

from app.core.services.authentication import (
    AuthenticationPersistenceError,
    is_token_version_current,
)
from app.core.services.token_revocation import (
    RevocationStoreUnavailable,
    is_token_revoked,
)


class JWTValidationUnavailable(RuntimeError):
    """Raised when authentication dependencies cannot validate a JWT."""


def _authentication_error():
    return (
        jsonify(
            {
                "error": {
                    "code": "invalid_token",
                    "message": "Authentication is no longer valid.",
                }
            }
        ),
        401,
    )


def _is_canonical_uuid4(value):
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == value


def register_jwt_callbacks(jwt):
    @jwt.token_in_blocklist_loader
    def check_jti_blocklist(_jwt_header, jwt_payload):
        jti = jwt_payload.get("jti")
        sid = jwt_payload.get("sid")
        if not isinstance(jti, str) or not jti or not _is_canonical_uuid4(sid):
            return True
        try:
            return is_token_revoked(jti, sid)
        except RevocationStoreUnavailable:
            raise JWTValidationUnavailable from None

    @jwt.token_verification_loader
    def verify_current_user(_jwt_header, jwt_payload):
        token_version = jwt_payload.get("token_version")
        user_id = jwt_payload.get("sub")
        if (
            type(token_version) is not int
            or token_version < 0
            or not isinstance(user_id, str)
            or not user_id
            or not _is_canonical_uuid4(jwt_payload.get("sid"))
        ):
            return False
        try:
            return is_token_version_current(user_id, token_version)
        except AuthenticationPersistenceError:
            raise JWTValidationUnavailable from None

    @jwt.invalid_token_loader
    def invalid_token(_reason):
        return _authentication_error()

    @jwt.expired_token_loader
    def expired_token(_jwt_header, _jwt_payload):
        return _authentication_error()

    @jwt.revoked_token_loader
    def revoked_token(_jwt_header, _jwt_payload):
        return _authentication_error()

    @jwt.unauthorized_loader
    def missing_token(_reason):
        return _authentication_error()

    @jwt.needs_fresh_token_loader
    def non_fresh_token(_jwt_header, _jwt_payload):
        return _authentication_error()

    @jwt.token_verification_failed_loader
    def failed_token_verification(_jwt_header, _jwt_payload):
        return _authentication_error()
