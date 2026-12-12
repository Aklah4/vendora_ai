# Imports each route blueprint and registers it on the app.
def register_blueprints(app):
    from app.api.routes.auth import bp as auth_bp
    from app.api.routes.business import bp as business_bp
    from app.api.routes.business_locations import bp as business_locations_bp
    from app.api.routes.health import bp as health_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(business_bp)
    app.register_blueprint(business_locations_bp)
    app.register_blueprint(health_bp)
