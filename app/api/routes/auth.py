import math
import time
import uuid

from flask import Blueprint, current_app, jsonify, make_response, request
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    get_csrf_token,
    get_jwt,
    get_jwt_identity,
    jwt_required,
    set_refresh_cookies,
    unset_refresh_cookies,
    verify_jwt_in_request,
)
from werkzeug.exceptions import BadRequest

from app.api.schemas.login import LoginValidationError, validate_login_payload
from app.api.schemas.owner_registration import (
    RegistrationValidationError,
    validate_owner_registration,
)
from app.core.services.authentication import (
    AuthenticationPersistenceError,
    InvalidCredentialsError,
    authenticate_user,
    increment_user_token_version,
    load_active_user_for_refresh,
)
from app.core.services.business_registration import (
    RegistrationConflictError,
    RegistrationPersistenceError,
    register_business_owner,
)
from app.core.services.token_revocation import (
    is_session_revoked,
    revoke_session_tokens,
)
from app.extensions import limiter

bp = Blueprint("auth", __name__, url_prefix="/api/v1/auth")


def _error_response(code, message, status, fields=None):
    error = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return jsonify({"error": error}), status


@bp.errorhandler(429)
def handle_rate_limit_exceeded(_error):
    return _error_response(
        "rate_limit_exceeded",
        "Too many login attempts. Please try again later.",
        429,
    )


def _read_json_object():
    if not request.is_json:
        return None, _error_response(
            "invalid_content_type", "Content-Type must be application/json.", 415
        )

    try:
        payload = request.get_json()
    except BadRequest:
        return None, _error_response(
            "invalid_json",
            "Request body must contain a valid JSON object.",
            400,
        )

    if not isinstance(payload, dict):
        return None, _error_response(
            "invalid_json",
            "Request body must contain a valid JSON object.",
            400,
        )
    return payload, None


def _refresh_account_or_error():
    try:
        return load_active_user_for_refresh(get_jwt_identity()), None
    except InvalidCredentialsError:
        return None, _error_response(
            "invalid_credentials",
            "Refresh session is no longer valid.",
            401,
        )
    except AuthenticationPersistenceError:
        current_app.logger.error("Refresh token account lookup failed.")
        return None, _error_response(
            "authentication_unavailable",
            "Authentication could not be verified. Please retry.",
            503,
        )


def _expire_legacy_refresh_cookie(response):
    response.set_cookie(
        current_app.config["JWT_REFRESH_COOKIE_NAME"],
        "",
        max_age=0,
        expires=0,
        path=current_app.config["JWT_REFRESH_COOKIE_LEGACY_PATH"],
        domain=current_app.config.get("JWT_COOKIE_DOMAIN"),
        secure=current_app.config["JWT_COOKIE_SECURE"],
        httponly=True,
        samesite=current_app.config["JWT_COOKIE_SAMESITE"],
    )


def _clear_refresh_cookies(response):
    unset_refresh_cookies(response)
    _expire_legacy_refresh_cookie(response)


def _invalid_token_response():
    return _error_response(
        "invalid_token",
        "Authentication is no longer valid.",
        401,
    )


@bp.post("/register")
def register_business_owner_route():
    payload, error_response = _read_json_object()
    if error_response is not None:
        return error_response

    try:
        registration = validate_owner_registration(payload)
    except RegistrationValidationError as error:
        return _error_response(
            "validation_error",
            "Registration request validation failed.",
            400,
            error.errors,
        )

    try:
        business, user = register_business_owner(
            business_name=registration.business_name,
            first_name=registration.first_name,
            last_name=registration.last_name,
            email=registration.email,
            password=registration.password,
        )
    except RegistrationConflictError:
        return _error_response(
            "registration_conflict",
            "Registration could not be completed with the provided details.",
            409,
        )
    except RegistrationPersistenceError:
        current_app.logger.error("Business owner registration database failure.")
        return _error_response(
            "registration_failed",
            "Registration could not be completed. Please try again.",
            500,
        )

    return (
        jsonify(
            {
                "message": "Business registered successfully.",
                "business": {
                    "id": business.id,
                    "name": business.name,
                },
                "user": {
                    "id": user.id,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "email": user.email,
                    "role": user.role,
                },
            }
        ),
        201,
    )


@bp.post("/login")
@limiter.limit("5 per minute")
def login():
    payload, error_response = _read_json_object()
    if error_response is not None:
        return error_response

    try:
        credentials = validate_login_payload(payload)
    except LoginValidationError as error:
        return _error_response(
            "validation_error",
            "Login request validation failed.",
            400,
            error.errors,
        )

    try:
        user, business = authenticate_user(
            email=credentials.email,
            password=credentials.password,
        )
    except InvalidCredentialsError:
        return _error_response(
            "invalid_credentials",
            "Email or password is incorrect.",
            401,
        )
    except AuthenticationPersistenceError:
        current_app.logger.error("User login database failure.")
        return _error_response(
            "authentication_unavailable",
            "Authentication could not be verified. Please retry.",
            503,
        )

    claims = {
        "business_id": user.business_id,
        "role": user.role,
        "token_version": user.token_version,
        "sid": str(uuid.uuid4()),
    }
    access_token = create_access_token(
        identity=user.id,
        additional_claims=claims,
    )
    refresh_token = create_refresh_token(
        identity=user.id,
        additional_claims=claims,
    )
    response = jsonify(
        {
            "message": "Login successful.",
            "access_token": access_token,
            "csrf_token": get_csrf_token(refresh_token),
            "user": {
                "id": user.id,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "email": user.email,
                "role": user.role,
            },
            "business": {
                "id": business.id,
                "name": business.name,
            },
        }
    )
    set_refresh_cookies(
        response,
        refresh_token,
        max_age=current_app.config["JWT_REFRESH_TOKEN_EXPIRES"],
    )
    _expire_legacy_refresh_cookie(response)
    response.headers["Cache-Control"] = "no-store"
    return response, 200


@bp.get("/refresh/csrf")
@jwt_required(refresh=True, locations=["cookies"])
def get_refresh_csrf():
    _, error_response = _refresh_account_or_error()
    if error_response is not None:
        return error_response

    response = jsonify({"csrf_token": get_jwt()["csrf"]})
    response.headers["Cache-Control"] = "no-store"
    return response, 200


@bp.post("/refresh")
@jwt_required(refresh=True, locations=["cookies"])
def refresh_access_token():
    account, error_response = _refresh_account_or_error()
    if error_response is not None:
        return error_response

    user, _business = account
    refresh_claims = get_jwt()
    if refresh_claims["exp"] <= time.time() or is_session_revoked(
        refresh_claims["sid"]
    ):
        return _invalid_token_response()
    access_token = create_access_token(
        identity=user.id,
        additional_claims={
            "business_id": user.business_id,
            "role": user.role,
            "token_version": user.token_version,
            "sid": refresh_claims["sid"],
        },
    )
    if refresh_claims["exp"] <= time.time() or is_session_revoked(
        refresh_claims["sid"]
    ):
        return _invalid_token_response()
    response = jsonify({"access_token": access_token, "token_type": "Bearer"})
    refresh_token = request.cookies[current_app.config["JWT_REFRESH_COOKIE_NAME"]]
    refresh_ttl = max(1, math.ceil(refresh_claims["exp"] - time.time()))
    set_refresh_cookies(response, refresh_token, max_age=refresh_ttl)
    _expire_legacy_refresh_cookie(response)
    response.headers["Cache-Control"] = "no-store"
    return response, 200


@bp.post("/logout")
@jwt_required(locations=["headers"])
def logout():
    access_claims = dict(get_jwt())
    _, refresh_claims = verify_jwt_in_request(
        refresh=True,
        locations=["cookies"],
    )
    if (
        access_claims.get("sub") != refresh_claims.get("sub")
        or access_claims.get("token_version") != refresh_claims.get("token_version")
        or access_claims.get("sid") != refresh_claims.get("sid")
        or access_claims.get("jti") == refresh_claims.get("jti")
    ):
        return _invalid_token_response()

    revoke_session_tokens(
        access_claims["jti"],
        access_claims["exp"],
        refresh_claims["jti"],
        refresh_claims["exp"],
        access_claims["sid"],
    )
    response = make_response("", 204)
    _clear_refresh_cookies(response)
    return response


@bp.post("/logout-all")
@jwt_required(locations=["headers"])
def logout_all():
    try:
        increment_user_token_version(get_jwt_identity())
    except InvalidCredentialsError:
        return _invalid_token_response()

    response = make_response("", 204)
    _clear_refresh_cookies(response)
    return response
