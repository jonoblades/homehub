import json
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.providers.open_meteo import OpenMeteoProvider
from app.storage.database import Database, utc_timestamp
from app.storage.provider_cache_repository import ProviderCacheRepository
from app.storage.weather_settings_repository import WeatherSettingsRepository


@pytest.fixture
def weather_api(tmp_path, monkeypatch):
    database = Database(tmp_path / "homehub.sqlite3")
    client = create_app(database=database).test_client()

    def unexpected_fetch(*args, **kwargs):
        pytest.fail("Weather GET must not fetch upstream data")

    monkeypatch.setattr(OpenMeteoProvider, "fetch", unexpected_fetch)
    return client, WeatherSettingsRepository(database), ProviderCacheRepository(database)


def _cache_weather(settings, cache, *, stale=False):
    provider = OpenMeteoProvider(settings.get_settings())
    now = datetime.now(timezone.utc)
    fetched = now - timedelta(minutes=31 if stale else 1)
    observed = int(fetched.timestamp())
    # A synthetic measurement isolates the read API from provider and network behaviour.
    payload = provider.normalise(json.dumps({
        "utc_offset_seconds": 0,
        "current": {"time": observed, "temperature_2m": 0, "weather_code": 45},
        "daily": {"time": [observed, observed + 86400, observed + 172800],
                  "temperature_2m_max": [2, 3, 4], "weather_code": [45, 1, 0]},
    }).encode())
    key = provider.provider_id, provider.cache_key
    expires = utc_timestamp(fetched + timedelta(minutes=30))
    cache.record_success(*key, json.dumps(payload), utc_timestamp(fetched), utc_timestamp(fetched), expires)
    if stale:
        cache.record_failure(*key, utc_timestamp(now), "timeout")
    return payload, utc_timestamp(fetched), expires


def test_weather_reads_distinguish_empty_cache_from_zero(weather_api):
    client, _, cache = weather_api
    settings = client.get("/api/weather/settings").get_json()
    assert settings["isDefault"] is True
    response = client.get("/api/weather")
    assert response.status_code == 200
    assert response.get_json() == {
        "state": "unavailable", "reason": "not_fetched", "location": settings,
        "current": None, "forecast": [], "units": None, "source": None,
        "fetchedAt": None, "expiresAt": None, "lastAttemptAt": None,
        "lastError": None, "isStale": False,
    }
    assert cache.get_refresh_state("open-meteo", "forecast") is None

    now = utc_timestamp()
    cache.record_failure("open-meteo", "forecast", now, "rate_limited")
    failed = client.get("/api/weather/current").get_json()
    assert failed["reason"] == "refresh_failed"
    assert failed["current"] is None
    assert "forecast" not in failed
    assert (failed["lastAttemptAt"], failed["lastError"]) == (now, "rate_limited")


@pytest.mark.parametrize("stale", [False, True])
def test_weather_reads_serve_combined_and_projected_cache_with_timestamps(weather_api, stale):
    client, settings, cache = weather_api
    payload, fetched, expires = _cache_weather(settings, cache, stale=stale)
    combined = client.get("/api/weather").get_json()
    assert combined["current"] == payload["current"]
    assert combined["current"]["temperature"] == 0
    assert combined["forecast"] == payload["forecast"]
    assert len(combined["forecast"]) == 3
    assert combined["source"] == payload["source"]
    assert combined["isStale"] is stale
    assert combined["state"] == ("stale" if stale else "fresh")
    assert (combined["fetchedAt"], combined["expiresAt"]) == (fetched, expires)
    assert combined["lastError"] == ("timeout" if stale else None)
    assert client.get("/api/weather/current").get_json() == {
        key: value for key, value in combined.items() if key != "forecast"
    }
    assert client.get("/api/weather/forecast").get_json() == {
        key: value for key, value in combined.items() if key != "current"
    }


@pytest.mark.parametrize("change", [
    {"latitude": 36},
    {"longitude": 139},
    {"timeZone": "Asia/Tokyo"},
    {"temperatureUnit": "fahrenheit"},
])
def test_settings_edits_hide_mismatched_weather_until_next_success(weather_api, change):
    client, settings, cache = weather_api
    _cache_weather(settings, cache)
    result = client.patch("/api/weather/settings", json=change)
    assert result.status_code == 200
    pending = client.get("/api/weather").get_json()
    assert pending["location"] == result.get_json()
    assert pending["state"] == "unavailable"
    assert pending["reason"] == "settings_changed"
    assert (pending["current"], pending["forecast"], pending["fetchedAt"]) == (None, [], None)
    assert cache.get_snapshot("open-meteo", "forecast")["payload"]["current"]["temperature"] == 0

    _cache_weather(settings, cache)
    updated = client.get("/api/weather").get_json()
    assert updated["state"] == "fresh"
    assert updated["location"] == result.get_json()
    assert updated["current"]["temperature"] == 0


def test_display_name_edit_does_not_invalidate_matching_weather(weather_api):
    client, settings, cache = weather_api
    _cache_weather(settings, cache)
    assert client.patch("/api/weather/settings", json={"displayName": "Home"}).status_code == 200
    result = client.get("/api/weather").get_json()
    assert result["location"]["displayName"] == "Home"
    assert result["state"] == "fresh"
