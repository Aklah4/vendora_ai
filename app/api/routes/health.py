from flask import Blueprint, jsonify

bp = Blueprint("health", __name__)


# Returns a simple OK so uptime checks and CI can confirm the app is running.
@bp.get("/health")
def health():
    return jsonify(status="ok")
