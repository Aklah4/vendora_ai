from flask import Flask

from app.core.config import Config, validate_production_config
from app.extensions import bcrypt, cors, db, jwt, limiter, migrate


# Builds the Flask app: loads config, attaches extensions, registers routes.
def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    validate_production_config(app.config)

    storage_uri = app.config.get("RATELIMIT_STORAGE_URI") or app.config.get("REDIS_URL")
    if not storage_uri:
        storage_uri = "memory://"
    app.config["RATELIMIT_STORAGE_URI"] = storage_uri

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
    bcrypt.init_app(app)
    limiter.init_app(app)
    cors.init_app(app, origins=app.config["CORS_ORIGINS"])

    from app.api.routes import register_blueprints
    from app.core import models  # noqa: F401  (so migrations see the tables)

    register_blueprints(app)

    return app
