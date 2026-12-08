# Imports each route blueprint and registers it on the app.
def register_blueprints(app):
    from app.api.routes.auth import bp as auth_bp
    from app.api.routes.health import bp as health_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(health_bp)
