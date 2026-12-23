from flask import Blueprint, jsonify

health_bp = Blueprint("health", __name__)


@health_bp.get("/api/health")
def health():
    return jsonify({
        "status": "healthy",
        "service": "homehub",
        "version": "0.1.0"
    })
