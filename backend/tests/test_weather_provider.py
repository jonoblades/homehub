import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from app.monitor.provider_refresh import ProviderRefresher
from app.providers.external import ProviderError
from app.providers.open_meteo import OpenMeteoProvider
from app.storage.database import Database, run_migrations
from app.storage.provider_cache_repository import ProviderCacheRepository
from app.weather_settings import DEFAULT_WEATHER_SETTINGS


@pytest.fixture
def forecast_response():
    # Excerpt of the 2026-12-23 Tokyo Open-Meteo probe (CC BY 4.0).
    return {
        "utc_offset_seconds": 32400,
        "timezone": "Asia/Tokyo",
        "current": {
            "time": 1798038900,
            "temperature_2m": 6.3,
            "weather_code": 61,
            "wind_speed_10m": 9.7,
            "precipitation": 0.4,
        },
        "daily": {
            "time": [1798038000, 1798124400, 1798210800],
            "weather_code": [63, 63, 73],
            "temperature_2m_max": [15.6, 7.2, 8.0],
            "temperature_2m_min": [5.9, 4.7, -0.4],
            "precipitation_sum": [15.3, 12.6, 1.5],
            "sunrise": [1798062504, 1798148930, 1798235353],
            "sunset": [1798097577, 1798184011, 1798270446],
        },
    }


@pytest.fixture
def tokyo():
    return OpenMeteoProvider(replace(
        DEFAULT_WEATHER_SETTINGS,
        display_name="Tokyo", latitude=35.68, longitude=139.69, time_zone="Asia/Tokyo",
    ))


def test_fetch_requests_one_configured_location_and_three_days_in_explicit_units(tokyo):
    provider = OpenMeteoProvider(replace(tokyo.settings, temperature_unit="fahrenheit"))
    requests = []

    def fetch(url):
        requests.append(urlsplit(url))
        return b"fixture"

    assert provider.fetch(fetch) == b"fixture"
    url, = requests
    assert (url.scheme, url.netloc, url.path) == ("https", "api.open-meteo.com", "/v1/forecast")
    assert parse_qs(url.query) == {
        "latitude": ["35.68"], "longitude": ["139.69"], "timezone": ["Asia/Tokyo"],
        "temperature_unit": ["fahrenheit"], "wind_speed_unit": ["kmh"],
        "precipitation_unit": ["mm"], "forecast_days": ["3"], "timeformat": ["unixtime"],
        "current": ["temperature_2m,weather_code,wind_speed_10m,precipitation"],
        "daily": ["temperature_2m_max,temperature_2m_min,weather_code,precipitation_sum,sunrise,sunset"],
    }


def test_missing_values_stay_null_without_losing_forecast_alignment(tokyo, forecast_response):
    forecast_response["current"] = {"temperature_2m": 0, "weather_code": 4, "wind_speed_10m": True}
    forecast_response["daily"]["temperature_2m_max"] = [None, 7.2]
    del forecast_response["daily"]["precipitation_sum"]
    result = tokyo.normalise(json.dumps(forecast_response).encode())
    assert result["current"] == {
        "observedAt": None, "temperature": 0, "weatherCode": 4, "description": None,
        "windSpeed": None, "precipitation": None,
    }
    assert [day["temperatureMax"] for day in result["forecast"]] == [None, 7.2, None]
    assert [day["precipitation"] for day in result["forecast"]] == [None, None, None]
    assert result["forecast"][2]["description"] == "Moderate snow"


@pytest.mark.parametrize(("body", "error"), [
    (b"{", "invalid_json"),
    (b"\xff", "invalid_json"),
    (b'{"current":{"temperature_2m":NaN}}', "invalid_json"),
    (b'{"current":{"temperature_2m":1e999}}', "invalid_payload"),
    (b"[]", "invalid_payload"),
    (b'{"current":{"time":1798038900},"daily":null}', "invalid_payload"),
    (b'{"error":true,"reason":"upstream detail"}', "provider_error"),
])
def test_unusable_responses_fail_with_safe_error_codes(tokyo, body, error):
    with pytest.raises(ProviderError) as failure:
        tokyo.normalise(body)
    assert failure.value.code == error


def test_solar_instants_stay_in_utc_across_london_dst():
    # London Open-Meteo archive probe spanning the 2026 spring change (CC BY 4.0).
    response = {
        "utc_offset_seconds": 0,
        "daily": {
            "time": [1774656000, 1774742400],
            "weather_code": [2, 1],
            "sunrise": [1774676723, 1774762986],
            "sunset": [1774722426, 1774808927],
        },
    }
    forecast = OpenMeteoProvider(DEFAULT_WEATHER_SETTINGS).normalise(
        json.dumps(response).encode()
    )["forecast"]
    assert [(day["date"], day["sunriseAt"], day["sunsetAt"]) for day in forecast] == [
        ("2026-03-28", "2026-03-28T05:45:23Z", "2026-03-28T18:27:06Z"),
        ("2026-03-29", "2026-03-29T05:43:06Z", "2026-03-29T18:28:47Z"),
    ]


@pytest.mark.parametrize(("start", "end_placeholder"), [
    (1797980400, 1797980400),  # Polar night, Longyearbyen forecast.
    (1781910000, 1781996400),  # Midnight sun, Longyearbyen archive.
])
def test_polar_boundary_placeholders_are_not_solar_events(start, end_placeholder):
    settings = replace(DEFAULT_WEATHER_SETTINGS, time_zone="Arctic/Longyearbyen")
    response = {
        "utc_offset_seconds": 3600,
        "daily": {"time": [start], "weather_code": [3], "sunrise": [start], "sunset": [end_placeholder]},
    }
    day, = OpenMeteoProvider(settings).normalise(json.dumps(response).encode())["forecast"]
    assert day["sunriseAt"] is None
    assert day["sunsetAt"] is None
    assert day["weatherCode"] == 3


def test_invalid_or_missing_solar_values_do_not_hide_verified_weather(tokyo, forecast_response):
    daily = forecast_response["daily"]
    daily["sunrise"] = [daily["sunrise"][1], "1798148930", None]
    daily["sunset"] = [1798097577, 10**30]
    forecast = tokyo.normalise(json.dumps(forecast_response).encode())["forecast"]
    assert [day["sunriseAt"] for day in forecast] == [None, None, None]
    assert [day["sunsetAt"] for day in forecast] == ["2026-12-24T07:32:57Z", None, None]
    assert [day["temperatureMax"] for day in forecast] == [15.6, 7.2, 8.0]


def test_refresh_caches_forecast_and_retains_it_on_rate_limit_and_timeout(
    tmp_path, monkeypatch, tokyo, forecast_response
):
    database = Database(tmp_path / "homehub.sqlite3")
    run_migrations(database)
    repository = ProviderCacheRepository(database)
    start = datetime(2026, 12, 23, 15, 16, tzinfo=timezone.utc)
    now = start
    refresher = ProviderRefresher(repository, clock=lambda: now)
    attempts = 0

    def upstream(url, *, policy):
        nonlocal attempts
        assert policy.timeout_seconds == 5
        attempts += 1
        if attempts > 1:
            raise ProviderError("rate_limited" if attempts == 2 else "timeout")
        return json.dumps(forecast_response).encode()

    monkeypatch.setattr("app.monitor.provider_refresh.fetch_http", upstream)
    assert refresher.refresh_if_due(tokyo)
    key = tokyo.provider_id, tokyo.cache_key
    fresh = repository.get_snapshot(*key, now=now)
    assert fresh["state"] == "fresh"
    assert fresh["lastSuccessAt"] == "2026-12-23T15:16:00Z"
    assert fresh["expiresAt"] == "2026-12-23T15:46:00Z"
    payload = fresh["payload"]
    assert payload["current"] == {
        "observedAt": "2026-12-23T15:15:00Z", "temperature": 6.3, "weatherCode": 61,
        "description": "Light rain", "windSpeed": 9.7, "precipitation": 0.4,
    }
    assert [day["date"] for day in payload["forecast"]] == [
        "2026-12-24", "2026-12-25", "2026-12-26",
    ]
    assert payload["forecast"][0]["temperatureMax"] == 15.6
    assert payload["forecast"][0]["sunriseAt"] == "2026-12-23T21:48:24Z"
    assert payload["forecast"][0]["sunsetAt"] == "2026-12-24T07:32:57Z"
    assert payload["location"] == tokyo.settings.as_dict()
    assert payload["units"] == {"temperature": "celsius", "windSpeed": "km/h", "precipitation": "mm"}
    assert payload["source"]["url"] == "https://open-meteo.com/"
    assert payload["source"]["license"] == "CC BY 4.0"

    now = start + timedelta(minutes=30)
    assert refresher.refresh_if_due(tokyo)
    stale = repository.get_snapshot(*key, now=now)
    assert stale["state"] == "stale"
    assert stale["lastError"] == "rate_limited"
    assert stale["payload"] == payload
    assert stale["lastSuccessAt"] == fresh["lastSuccessAt"]
    assert stale["expiresAt"] == fresh["expiresAt"]

    now = start + timedelta(minutes=89)
    assert not refresher.refresh_if_due(tokyo)
    now = start + timedelta(minutes=90)
    assert refresher.refresh_if_due(tokyo)
    after_timeout = repository.get_snapshot(*key, now=now)
    assert after_timeout["lastError"] == "timeout"
    assert after_timeout["payload"] == payload
    assert attempts == 3
