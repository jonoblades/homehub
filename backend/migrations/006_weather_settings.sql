CREATE TABLE weather_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    display_name TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 100),
    latitude REAL NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude REAL NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    time_zone TEXT NOT NULL,
    temperature_unit TEXT NOT NULL CHECK (temperature_unit IN ('celsius', 'fahrenheit'))
);
