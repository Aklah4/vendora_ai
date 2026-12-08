import secrets

import pytest
from limits.storage import RedisStorage

from app import create_app
from app.core.config import ProductionConfigurationError
from app.extensions import limiter as limiter_extension


class ProductionConfig:
    APP_ENV = "production"
    TESTING = True
    SECRET_KEY = secrets.token_urlsafe(48)
    JWT_SECRET_KEY = secrets.token_urlsafe(48)
    REDIS_URL = "redis://redis.example.invalid:6379/4"
    RATELIMIT_STORAGE_URI = REDIS_URL
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ("https://frontend.example.test",)
    JWT_COOKIE_SECURE = True
    JWT_COOKIE_SAMESITE = "Lax"


class MissingSecretKeyConfig(ProductionConfig):
    SECRET_KEY = None


class MissingJwtSecretKeyConfig(ProductionConfig):
    JWT_SECRET_KEY = None


class MissingRedisConfig(ProductionConfig):
    REDIS_URL = None
    RATELIMIT_STORAGE_URI = None


class MissingCorsConfig(ProductionConfig):
    CORS_ORIGINS = ()


class SharedProductionSecretConfig(ProductionConfig):
    JWT_SECRET_KEY = ProductionConfig.SECRET_KEY


class DevelopmentConfig:
    APP_ENV = "development"
    TESTING = True
    SECRET_KEY = "dev-secret-change-me"
    JWT_SECRET_KEY = "dev-jwt-secret-change-me"
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ("http://localhost:5173",)
    JWT_COOKIE_SECURE = False
    JWT_COOKIE_SAMESITE = "Lax"


class WildcardCorsConfig(DevelopmentConfig):
    CORS_ORIGINS = ("*",)


class InsecureCrossSiteCookieConfig(DevelopmentConfig):
    JWT_COOKIE_SAMESITE = "None"


class SecureCrossSiteCookieConfig(DevelopmentConfig):
    JWT_COOKIE_SECURE = True
    JWT_COOKIE_SAMESITE = "None"


def test_valid_production_config_uses_configured_redis_storage():
    app = create_app(ProductionConfig)

    assert app.config["RATELIMIT_STORAGE_URI"] == ProductionConfig.REDIS_URL
    assert app.config["JWT_COOKIE_SECURE"] is True
    jwt_redis = app.extensions["vendora_jwt_redis"]
    connection_kwargs = jwt_redis.connection_pool.connection_kwargs
    assert connection_kwargs["socket_connect_timeout"] == 2
    assert connection_kwargs["socket_timeout"] == 2
    assert connection_kwargs.get("host") == "redis.example.invalid"
    assert jwt_redis.connection_pool._created_connections == 0
    assert isinstance(limiter_extension.storage, RedisStorage)
    redis_client = limiter_extension.storage.storage
    assert redis_client.connection_pool.connection_kwargs["host"] == (
        "redis.example.invalid"
    )
    assert redis_client.connection_pool.connection_kwargs["db"] == 4


def test_production_requires_secret_key():
    with pytest.raises(ProductionConfigurationError, match="SECRET_KEY"):
        create_app(MissingSecretKeyConfig)


def test_production_requires_jwt_secret_key():
    with pytest.raises(ProductionConfigurationError, match="JWT_SECRET_KEY"):
        create_app(MissingJwtSecretKeyConfig)


def test_production_requires_redis_storage():
    with pytest.raises(ProductionConfigurationError, match="REDIS_URL"):
        create_app(MissingRedisConfig)


def test_production_requires_explicit_cors_origins():
    with pytest.raises(ProductionConfigurationError, match="CORS_ORIGINS"):
        create_app(MissingCorsConfig)


def test_production_requires_distinct_signing_keys():
    with pytest.raises(ProductionConfigurationError, match="distinct"):
        create_app(SharedProductionSecretConfig)


def test_development_config_remains_usable_without_redis():
    app = create_app(DevelopmentConfig)

    assert app.config["SECRET_KEY"] == DevelopmentConfig.SECRET_KEY
    assert app.config["JWT_SECRET_KEY"] == DevelopmentConfig.JWT_SECRET_KEY
    assert app.config["RATELIMIT_STORAGE_URI"] == "memory://"
    assert app.extensions["vendora_jwt_redis"] is None


def test_redis_timeouts_must_be_positive_and_finite():
    class InvalidTimeoutConfig(DevelopmentConfig):
        JWT_REDIS_SOCKET_TIMEOUT_SECONDS = float("inf")

    with pytest.raises(ValueError, match="positive finite number"):
        create_app(InvalidTimeoutConfig)


def test_credentialed_cors_rejects_wildcard_origins():
    with pytest.raises(ValueError, match="non-wildcard"):
        create_app(WildcardCorsConfig)


def test_same_site_none_requires_secure_cookies():
    with pytest.raises(ValueError, match="JWT_COOKIE_SECURE=True"):
        create_app(InsecureCrossSiteCookieConfig)


def test_same_site_none_is_allowed_with_secure_cookies():
    app = create_app(SecureCrossSiteCookieConfig)

    assert app.config["JWT_COOKIE_SAMESITE"] == "None"
    assert app.config["JWT_COOKIE_SECURE"] is True
