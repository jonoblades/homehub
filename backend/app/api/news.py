from flask import Blueprint, jsonify

from app.providers.rss import RssProvider


def create_news_blueprint(feeds, cache_repository):
    blueprint = Blueprint("news", __name__)

    @blueprint.get("/api/news")
    def get_news():
        sources = []
        for feed in feeds:
            snapshot = cache_repository.get_snapshot(RssProvider.provider_id, feed.cache_key)
            payload = snapshot["payload"]
            sources.append({
                "name": feed.name,
                "attribution": feed.attribution,
                "licenseUrl": feed.license_url,
                "state": snapshot["state"],
                "items": payload["items"] if payload is not None else [],
                "fetchedAt": snapshot["lastSuccessAt"],
                "expiresAt": snapshot["expiresAt"],
                "lastAttemptAt": snapshot["lastAttemptAt"],
                "lastError": snapshot["lastError"],
            })
        return jsonify({"feeds": sources})

    return blueprint
