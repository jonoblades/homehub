from flask import Blueprint, jsonify

from app.api.request_helpers import is_local_request, json_object
from app.providers.open_meteo import OpenMeteoProvider
from app.weather_settings import WeatherSettingsError


_DATA_SETTINGS = ("latitude", "longitude", "timeZone", "temperatureUnit")


def create_weather_blueprint(settings_repository, cache_repository):
    blueprint = Blueprint("weather", __name__)

    @blueprint.get("/api/weather")
    @blueprint.get("/api/weather/current", defaults={"part": "current"})
    @blueprint.get("/api/weather/forecast", defaults={"part": "forecast"})
    def get_weather(part=None):
        location = settings_repository.get_settings().as_dict()
        snapshot = cache_repository.get_snapshot(OpenMeteoProvider.provider_id, OpenMeteoProvider.cache_key)
        weather = _weather_response(location, snapshot)
        if part is not None:
            weather.pop("forecast" if part == "current" else "current")
        return jsonify(weather)

    @blueprint.get("/api/weather/settings")
    def get_weather_settings():
        return jsonify(settings_repository.get_settings().as_dict())

    @blueprint.patch("/api/weather/settings")
    def update_weather_settings():
        if not is_local_request():
            return jsonify({
                "error": "Weather settings can be changed only from localhost in this development build"
            }), 403
        payload, error_response = json_object()
        if error_response is not None:
            return error_response
        try:
            settings = settings_repository.update_settings(payload)
        except WeatherSettingsError as error:
            return jsonify({"error": str(error), "fields": error.fields}), 400
        return jsonify(settings.as_dict())

    return blueprint


def _weather_response(location, snapshot):
    payload = snapshot["payload"]
    state = snapshot["state"]
    reason = None
    error = snapshot["lastError"]
    if payload is None:
        reason = "refresh_failed" if error else "not_fetched"
    elif any(payload["location"][key] != location[key] for key in _DATA_SETTINGS):
        # A settings edit does not invalidate the cache row or bypass worker backoff.
        payload = None
        state = "unavailable"
        reason = "settings_changed"
        error = None

    return {
        "state": state,
        "reason": reason,
        "location": location,
        "current": payload["current"] if payload is not None else None,
        "forecast": payload["forecast"] if payload is not None else [],
        "units": payload["units"] if payload is not None else None,
        "source": payload["source"] if payload is not None else None,
        "fetchedAt": snapshot["lastSuccessAt"] if payload is not None else None,
        "expiresAt": snapshot["expiresAt"] if payload is not None else None,
        "lastAttemptAt": snapshot["lastAttemptAt"] if reason != "settings_changed" else None,
        "lastError": error,
        "isStale": state == "stale",
    }
