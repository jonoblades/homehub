import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_FIELDS = {
    "displayName": "display_name",
    "latitude": "latitude",
    "longitude": "longitude",
    "timeZone": "time_zone",
    "temperatureUnit": "temperature_unit",
}


@dataclass(frozen=True)
class WeatherSettings:
    display_name: str
    latitude: float
    longitude: float
    time_zone: str
    temperature_unit: str

    def as_dict(self):
        return {
            **{name: getattr(self, field) for name, field in _FIELDS.items()},
            "isDefault": (self.latitude, self.longitude)
            == (DEFAULT_WEATHER_SETTINGS.latitude, DEFAULT_WEATHER_SETTINGS.longitude),
        }


DEFAULT_WEATHER_SETTINGS = WeatherSettings(
    "Cumbernauld, Glasgow, UK", 55.9457, -3.9925, "Europe/London", "celsius"
)


class WeatherSettingsError(ValueError):
    def __init__(self, fields):
        super().__init__("Invalid weather settings")
        self.fields = fields


def validate_weather_updates(payload):
    if not payload:
        raise WeatherSettingsError({"settings": "Provide at least one setting"})

    errors = {}
    updates = {}
    for name, value in payload.items():
        if name not in _FIELDS:
            errors[name] = "Unknown or read-only field"
            continue
        if name == "displayName":
            value = value.strip() if isinstance(value, str) else None
            if not value or len(value) > 100 or not value.isprintable():
                errors[name] = "Use 1 to 100 printable characters"
        elif name in {"latitude", "longitude"}:
            limit = 90 if name == "latitude" else 180
            if type(value) not in (int, float) or not -limit <= value <= limit:
                errors[name] = f"Use a number from {-limit} to {limit}"
            else:
                value = float(value)
        elif name == "timeZone" and not _valid_time_zone(value):
            errors[name] = "Use an available IANA time zone, such as Europe/London"
        elif name == "temperatureUnit" and value not in ("celsius", "fahrenheit"):
            errors[name] = "Use celsius or fahrenheit"
        updates[_FIELDS[name]] = value
    if errors:
        raise WeatherSettingsError(errors)
    return updates


def _valid_time_zone(value):
    if (
        not isinstance(value, str)
        or len(value) > 100
        or not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", value)
        or value in {"localtime", "posixrules"}
        or value.startswith(("posix/", "right/"))
    ):
        return False
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError:
        return False
    return True
