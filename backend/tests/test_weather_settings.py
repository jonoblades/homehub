import pytest

from app import create_app
from app.storage.database import Database
from app.storage.weather_settings_repository import WeatherSettingsRepository


@pytest.fixture
def weather_app(tmp_path):
    database = Database(tmp_path / "homehub.sqlite3")
    app = create_app(database=database)
    return app.test_client(), WeatherSettingsRepository(database)


def test_local_patch_persists_partial_settings_without_refreshing(weather_app, monkeypatch):
    client, repository = weather_app
    default = repository.get_settings().as_dict()
    assert default["displayName"] == "Cumbernauld, Glasgow, UK"
    assert default["isDefault"] is True
    assert default["timeZone"] == "Europe/London"

    def unexpected_fetch(*args, **kwargs):
        pytest.fail("Settings updates must not fetch upstream data")

    monkeypatch.setattr("app.monitor.provider_refresh.fetch_http", unexpected_fetch)
    settings_url = "/api/weather/settings"
    response = client.patch(settings_url, json={"temperatureUnit": "fahrenheit"})
    assert response.status_code == 200
    assert response.get_json()["isDefault"] is True
    response = client.patch(
        settings_url,
        json={"displayName": " Tokyo ", "latitude": 35.68, "longitude": 139.69, "timeZone": "Asia/Tokyo"},
        environ_overrides={"REMOTE_ADDR": "::1"},
    )
    assert response.status_code == 200
    assert response.get_json() == repository.get_settings().as_dict() == {
        "displayName": "Tokyo", "latitude": 35.68, "longitude": 139.69,
        "timeZone": "Asia/Tokyo", "temperatureUnit": "fahrenheit", "isDefault": False,
    }


def test_remote_patch_cannot_change_settings_using_forwarded_address(weather_app):
    client, repository = weather_app
    response = client.patch(
        "/api/weather/settings",
        json={"temperatureUnit": "fahrenheit"},
        environ_overrides={"REMOTE_ADDR": "192.0.2.4"},
        headers={"X-Forwarded-For": "127.0.0.1"},
    )
    assert response.status_code == 403
    assert repository.get_settings().temperature_unit == "celsius"


@pytest.mark.parametrize(("patch", "field"), [
    ({"latitude": True}, "latitude"),
    ({"longitude": 181}, "longitude"),
    ({"latitude": float("nan")}, "latitude"),
    ({"displayName": " "}, "displayName"),
    ({"timeZone": "../Europe/London"}, "timeZone"),
    ({"timeZone": "Not/IANA"}, "timeZone"),
    ({"temperatureUnit": "kelvin"}, "temperatureUnit"),
    ({"isDefault": True}, "isDefault"),
    ({}, "settings"),
])
def test_invalid_patch_reports_field_and_preserves_settings(weather_app, patch, field):
    client, repository = weather_app
    before = repository.get_settings()
    response = client.patch("/api/weather/settings", json=patch)
    assert response.status_code == 400
    assert field in response.get_json()["fields"]
    assert repository.get_settings() == before


def test_settings_patch_requires_a_json_object(weather_app):
    client, _ = weather_app
    response = client.patch("/api/weather/settings", json=[])
    assert response.status_code == 400
    assert response.get_json()["error"] == "Request body must be a JSON object"
