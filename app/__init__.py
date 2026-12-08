from flask import Flask, jsonify
from redis import Redis

from app.core.config import Config, validate_production_config
from app.core.services.authentication import AuthenticationPersistenceError
from app.core.services.jwt_validation import (
    JWTValidationUnavailable,
    register_jwt_callbacks,
)
from app.core.services.token_revocation import RevocationStoreUnavailable
from app.extensions import bcrypt, cors, db, jwt, limiter, migrate


# Builds the Flask app: loads config, attaches extensions, registers routes.
def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    app_env = str(app.config.get("APP_ENV", "development")).strip().lower()
    app.config.setdefault("JWT_COOKIE_SECURE", app_env in {"prod", "production"})
    for key in (
        "JWT_COOKIE_SAMESITE",
        "JWT_COOKIE_DOMAIN",
        "JWT_COOKIE_CSRF_PROTECT",
        "JWT_CSRF_IN_COOKIES",
        "JWT_REFRESH_COOKIE_NAME",
        "JWT_REFRESH_COOKIE_PATH",
        "JWT_REFRESH_COOKIE_LEGACY_PATH",
        "JWT_REFRESH_CSRF_COOKIE_NAME",
        "JWT_REFRESH_CSRF_COOKIE_PATH",
        "JWT_REFRESH_CSRF_HEADER_NAME",
        "JWT_REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS",
        "JWT_REDIS_SOCKET_TIMEOUT_SECONDS",
    ):
        app.config.setdefault(key, getattr(Config, key))
    validate_production_config(app.config)

    storage_uri = app.config.get("RATELIMIT_STORAGE_URI") or app.config.get("REDIS_URL")
    if not storage_uri:
        storage_uri = "memory://"
    app.config["RATELIMIT_STORAGE_URI"] = storage_uri
    redis_url = app.config.get("REDIS_URL")
    app.extensions["vendora_jwt_redis"] = (
        Redis.from_url(
            redis_url,
            socket_connect_timeout=app.config[
                "JWT_REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS"
            ],
            socket_timeout=app.config["JWT_REDIS_SOCKET_TIMEOUT_SECONDS"],
            decode_responses=True,
        )
        if redis_url
        else None
    )

    cors_origins = app.config.get("CORS_ORIGINS", [])
    if not isinstance(cors_origins, (list, tuple, set)) or any(
        not isinstance(origin, str) or "*" in origin for origin in cors_origins
    ):
        raise ValueError(
            "Credentialed CORS requires an explicit list of non-wildcard origins."
        )

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
    register_jwt_callbacks(jwt)
    bcrypt.init_app(app)
    limiter.init_app(app)
    cors.init_app(app, origins=cors_origins, supports_credentials=True)

    def handle_jwt_validation_unavailable(_error):
        app.logger.error("JWT validation dependency unavailable.")
        return (
            jsonify(
                {
                    "error": {
                        "code": "authentication_unavailable",
                        "message": (
                            "Authentication could not be verified. Please retry."
                        ),
                    }
                }
            ),
            503,
        )

    app.register_error_handler(
        JWTValidationUnavailable,
        handle_jwt_validation_unavailable,
    )
    app.register_error_handler(
        AuthenticationPersistenceError,
        handle_jwt_validation_unavailable,
    )
    app.register_error_handler(
        RevocationStoreUnavailable,
        handle_jwt_validation_unavailable,
    )

    from app.api.routes import register_blueprints
    from app.core import models  # noqa: F401  (so migrations see the tables)

    register_blueprints(app)

    return app
