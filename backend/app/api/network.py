import ipaddress
import sqlite3

from flask import Blueprint, jsonify, request

from app.services.network_service import NetworkValidationError


def create_network_blueprint(network_service):
    blueprint = Blueprint("network", __name__)

    @blueprint.get("/api/network/status")
    def network_status():
        return jsonify(network_service.get_internet_status())

    @blueprint.get("/api/network/devices")
    def network_devices():
        return jsonify({"devices": network_service.list_devices()})

    @blueprint.get("/api/network/devices/<target_id>")
    def network_device(target_id):
        device = network_service.get_device(target_id)
        if device is None:
            return jsonify({"error": "Network device not found"}), 404
        return jsonify(device)

    @blueprint.post("/api/network/devices")
    def create_network_device():
        if not _is_local_request():
            return _local_only_error()
        payload = _json_object()
        if payload[1] is not None:
            return payload[1]
        try:
            device = network_service.create_device(payload[0])
        except NetworkValidationError as error:
            return jsonify({"error": str(error), "fields": error.fields}), 400
        except sqlite3.IntegrityError:
            return jsonify({"error": "A network device with this ID already exists"}), 409
        return jsonify(device), 201

    @blueprint.patch("/api/network/devices/<target_id>")
    def update_network_device(target_id):
        if not _is_local_request():
            return _local_only_error()
        payload = _json_object()
        if payload[1] is not None:
            return payload[1]
        try:
            device = network_service.update_device(target_id, payload[0])
        except NetworkValidationError as error:
            return jsonify({"error": str(error), "fields": error.fields}), 400
        if device is None:
            return jsonify({"error": "Network device not found"}), 404
        return jsonify(device)

    @blueprint.delete("/api/network/devices/<target_id>")
    def delete_network_device(target_id):
        if not _is_local_request():
            return _local_only_error()
        if not network_service.delete_device(target_id):
            return jsonify({"error": "Network device not found"}), 404
        return jsonify({"deleted": True})

    return blueprint


def _json_object():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, (jsonify({"error": "Request body must be a JSON object"}), 400)
    return payload, None


def _is_local_request():
    try:
        return ipaddress.ip_address(request.remote_addr).is_loopback
    except (TypeError, ValueError):
        return False


def _local_only_error():
    return jsonify({
        "error": "Device management is available only from localhost in this development build"
    }), 403
