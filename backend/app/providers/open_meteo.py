import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from app.providers.external import WEATHER_REFRESH_POLICY, ProviderError
from app.storage.database import utc_timestamp
from app.weather_settings import WeatherSettings


_ENDPOINT = "https://api.open-meteo.com/v1/forecast"
_CURRENT_FIELDS = ("temperature_2m", "weather_code", "wind_speed_10m", "precipitation")
_DAILY_FIELDS = (
    "temperature_2m_max", "temperature_2m_min", "weather_code", "precipitation_sum",
    "sunrise", "sunset",
)
_FORECAST_DAYS = 3
_CONDITIONS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Heavy drizzle",
    56: "Light freezing drizzle", 57: "Heavy freezing drizzle",
    61: "Light rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Light snow", 73: "Moderate snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light rain showers", 81: "Moderate rain showers", 82: "Heavy rain showers",
    85: "Light snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with light hail", 99: "Thunderstorm with heavy hail",
}


class OpenMeteoProvider:
    provider_id = "open-meteo"
    cache_key = "forecast"
    policy = WEATHER_REFRESH_POLICY

    def __init__(self, settings: WeatherSettings):
        self.settings = settings

    def fetch(self, fetch_http):
        query = urlencode({
            "latitude": self.settings.latitude,
            "longitude": self.settings.longitude,
            "timezone": self.settings.time_zone,
            "temperature_unit": self.settings.temperature_unit,
            "wind_speed_unit": "kmh",
            "precipitation_unit": "mm",
            "forecast_days": _FORECAST_DAYS,
            "timeformat": "unixtime",
            "current": ",".join(_CURRENT_FIELDS),
            "daily": ",".join(_DAILY_FIELDS),
        })
        return fetch_http(f"{_ENDPOINT}?{query}")

    def normalise(self, response: bytes) -> dict:
        try:
            data = json.loads(response.decode("utf-8"), parse_constant=_reject_nonfinite)
        except (ValueError, RecursionError) as error:
            raise ProviderError("invalid_json") from error
        if not isinstance(data, dict):
            raise ProviderError("invalid_payload")
        if data.get("error") is True:
            raise ProviderError("provider_error")

        model = _section(data, "current")
        instant = _instant(model.get("time"))
        code = _weather_code(model.get("weather_code"))
        current = {
            "observedAt": utc_timestamp(instant) if instant is not None else None,
            "temperature": _number(model.get("temperature_2m")),
            "weatherCode": code,
            "description": _CONDITIONS.get(code),
            "windSpeed": _number(model.get("wind_speed_10m")),
            "precipitation": _number(model.get("precipitation")),
        }
        forecast = _forecast(
            _section(data, "daily"), data.get("utc_offset_seconds"), self.settings.time_zone
        )
        if not any(current[key] is not None for key in (
            "temperature", "weatherCode", "windSpeed", "precipitation"
        )) and not any(
            day[key] is not None
            for day in forecast
            for key in ("temperatureMax", "temperatureMin", "weatherCode", "precipitation")
        ):
            raise ProviderError("invalid_payload")

        return {
            "location": self.settings.as_dict(),
            "units": {
                "temperature": self.settings.temperature_unit,
                "windSpeed": "km/h",
                "precipitation": "mm",
            },
            "current": current,
            "forecast": forecast,
            "source": {
                "name": "Open-Meteo",
                "url": "https://open-meteo.com/",
                "license": "CC BY 4.0",
                "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
                "changes": "Fields selected, times reformatted and weather codes described by HomeHub.",
            },
        }


def _reject_nonfinite(value):
    raise ValueError(f"{value} is not valid JSON")


def _section(data, key):
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ProviderError("invalid_payload")
    return value


def _number(value):
    return value if type(value) in (int, float) and -float("inf") < value < float("inf") else None


def _weather_code(value):
    return value if type(value) is int and 0 <= value <= 99 else None


def _instant(value):
    if type(value) is int:
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _daily_value(daily, key, index):
    values = daily.get(key)
    return values[index] if isinstance(values, list) and index < len(values) else None


def _daylight_time(value, start, date, location_zone):
    # Open-Meteo uses the daily boundaries as placeholders during polar day/night.
    if value in (start, start + 86400):
        return None
    instant = _instant(value)
    if instant is not None:
        try:
            if instant.astimezone(location_zone).date() == date:
                return utc_timestamp(instant)
        except OverflowError:
            return None
    return None


def _forecast(daily, offset, time_zone):
    times = daily.get("time")
    if not isinstance(times, list) or type(offset) is not int or not -86400 < offset < 86400:
        return []
    zone = timezone(timedelta(seconds=offset))
    location_zone = ZoneInfo(time_zone)
    days = []
    for index, value in enumerate(times[:_FORECAST_DAYS]):
        instant = _instant(value)
        if instant is None:
            continue
        try:
            date = instant.astimezone(zone).date()
        except OverflowError:
            continue
        code = _weather_code(_daily_value(daily, "weather_code", index))
        days.append({
            "date": date.isoformat(),
            "temperatureMax": _number(_daily_value(daily, "temperature_2m_max", index)),
            "temperatureMin": _number(_daily_value(daily, "temperature_2m_min", index)),
            "weatherCode": code,
            "description": _CONDITIONS.get(code),
            "precipitation": _number(_daily_value(daily, "precipitation_sum", index)),
            "sunriseAt": _daylight_time(_daily_value(daily, "sunrise", index), value, date, location_zone),
            "sunsetAt": _daylight_time(_daily_value(daily, "sunset", index), value, date, location_zone),
        })
    return days
