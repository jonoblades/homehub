from flask import Blueprint, jsonify


def create_system_blueprint(system_service):
    blueprint = Blueprint("system", __name__)

    @blueprint.get("/api/system/status")
    def system_status():
        return jsonify(system_service.get_status())

    return blueprint
