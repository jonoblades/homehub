from contextlib import closing
from dataclasses import replace

from app.weather_settings import DEFAULT_WEATHER_SETTINGS, WeatherSettings, validate_weather_updates


class WeatherSettingsRepository:
    def __init__(self, database):
        self.database = database

    def get_settings(self):
        with closing(self.database.connect()) as connection:
            return self._get_settings(connection)

    def update_settings(self, payload):
        updates = validate_weather_updates(payload)
        with closing(self.database.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._get_settings(connection)
            settings = replace(current, **updates)
            if settings == current:
                return current
            connection.execute(
                """
                INSERT INTO weather_settings (
                    id, display_name, latitude, longitude, time_zone, temperature_unit
                ) VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    display_name = excluded.display_name,
                    latitude = excluded.latitude,
                    longitude = excluded.longitude,
                    time_zone = excluded.time_zone,
                    temperature_unit = excluded.temperature_unit
                """,
                (settings.display_name, settings.latitude, settings.longitude,
                 settings.time_zone, settings.temperature_unit),
            )
            return settings

    @staticmethod
    def _get_settings(connection):
        row = connection.execute(
            """
            SELECT display_name, latitude, longitude, time_zone, temperature_unit
            FROM weather_settings WHERE id = 1
            """
        ).fetchone()
        return DEFAULT_WEATHER_SETTINGS if row is None else WeatherSettings(**row)
