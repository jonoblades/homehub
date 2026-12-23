from pathlib import Path


def create_app(system_service=None, network_service=None, *, database=None):
    from flask import Flask, send_from_directory

    from app.api.health import health_bp
    from app.api.network import create_network_blueprint
    from app.api.news import create_news_blueprint
    from app.api.system import create_system_blueprint
    from app.api.weather import create_weather_blueprint
    from app.providers.rss import load_news_feeds
    from app.services.network_service import NetworkService
    from app.services.system_service import SystemService
    from app.storage.database import Database, run_migrations
    from app.storage.network_repository import NetworkRepository
    from app.storage.provider_cache_repository import ProviderCacheRepository
    from app.storage.weather_settings_repository import WeatherSettingsRepository

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    app = Flask(__name__)
    app.register_blueprint(health_bp)
    app.register_blueprint(create_system_blueprint(system_service or SystemService()))
    if database is None:
        database_path = Path(__file__).resolve().parents[1] / "instance" / "homehub.sqlite3"
        database = Database(database_path)
    run_migrations(database)
    if network_service is None:
        network_service = NetworkService(NetworkRepository(database))
    cache_repository = ProviderCacheRepository(database)
    app.register_blueprint(create_network_blueprint(network_service))
    app.register_blueprint(create_news_blueprint(load_news_feeds(), cache_repository))
    app.register_blueprint(create_weather_blueprint(
        WeatherSettingsRepository(database), cache_repository
    ))

    @app.get("/")
    @app.get("/system")
    @app.get("/settings")
    def frontend_routes():
        return send_from_directory(frontend_dir, "index.html")

    @app.get("/<path:asset_path>")
    def frontend_assets(asset_path):
        static_asset = frontend_dir / asset_path
        if static_asset.is_file():
            return send_from_directory(frontend_dir, asset_path)
        return send_from_directory(frontend_dir, "index.html"), 404

    @app.get("/api/<path:api_path>")
    def unknown_api(api_path):
        return {"error": "API endpoint not found"}, 404

    return app