import json
from datetime import datetime, timedelta, timezone
from fcntl import LOCK_EX, flock
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest

from app import create_app
from app.monitor import provider_refresh, worker
from app.monitor.checks import CheckResult
from app.monitor.provider_refresh import HouseholdRefresh, ProviderRefresher
from app.providers.external import ProviderError
from app.providers.rss import load_news_feeds
from app.storage.database import Database, run_migrations
from app.storage.provider_cache_repository import ProviderCacheRepository
from app.storage.weather_settings_repository import WeatherSettingsRepository


NEWS_URL = "https://news.example.org/feed"
NEWS_CONFIG = json.dumps([{"name": "News", "url": NEWS_URL}])
WEATHER_KEY = ("open-meteo", "forecast")
WEATHER = b'{"current":{"temperature_2m":12}}'
NEWS = b"<rss><channel><item><title>Headline</title></item></channel></rss>"


def test_cli_refreshes_before_page_views_and_restarts_without_duplicate_requests(
    tmp_path, monkeypatch
):
    database = Database(tmp_path / "homehub.sqlite3")
    monkeypatch.setenv("HOMEHUB_NEWS_FEEDS", NEWS_CONFIG)
    monkeypatch.setattr(worker.signal, "signal", lambda *_args: None)
    app = create_app(database=database)
    first, second = app.test_client(), app.test_client()
    assert first.get("/api/weather").get_json()["reason"] == "not_fetched"
    assert second.get("/api/news").get_json()["feeds"][0]["state"] == "unavailable"
    requests = []

    def fetch(url, *, policy):
        requests.append(url)
        if url == NEWS_URL:
            assert policy.public_only
            return NEWS
        assert parse_qs(urlsplit(url).query)["temperature_unit"] == ["fahrenheit"]
        return WEATHER

    monkeypatch.setattr(provider_refresh, "fetch_http", fetch)
    assert first.patch("/api/weather/settings", json={"temperatureUnit": "fahrenheit"}).status_code == 200
    assert not requests

    class TwoPasses:
        def __init__(self):
            self.passes = 0
            self.initial_requests = len(requests)

        def is_set(self):
            return self.passes == 2

        def wait(self, _timeout):
            self.passes += 1
            if self.passes == 1:
                assert len(requests) - self.initial_requests <= 1

    run_forever = worker.MonitorWorker.run_forever
    monkeypatch.setattr(
        worker.MonitorWorker, "run_forever", lambda self, _event: run_forever(self, TwoPasses())
    )
    args = ["--database", database.database_path]
    assert worker.main(args) == 0
    assert len(requests) == 2 and requests[1] == NEWS_URL

    for client in (first, second, first):
        assert client.get("/api/weather").get_json()["current"]["temperature"] == 12
        assert client.get("/api/news").get_json()["feeds"][0]["items"][0]["title"] == "Headline"
    assert worker.main(args) == 0
    assert len(requests) == 2


@pytest.mark.parametrize("failure", ["timeout", "connection_error", "rate_limited", "invalid_json"])
def test_worker_preserves_expired_weather_through_failure_and_recovery(tmp_path, monkeypatch, failure):
    database = Database(tmp_path / "homehub.sqlite3")
    run_migrations(database)
    cache = ProviderCacheRepository(database)
    start = datetime.now(timezone.utc).replace(microsecond=0)
    elapsed = 0
    requests = []

    def clock():
        return start + timedelta(seconds=elapsed)

    def fetch(url, *, policy):
        requests.append(url)
        if url == NEWS_URL:
            return NEWS
        if elapsed == 1800:
            if failure == "invalid_json":
                return b"{"
            raise ProviderError(failure)
        return WEATHER

    monkeypatch.setattr(provider_refresh, "fetch_http", fetch)

    def household():
        return HouseholdRefresh(
            ProviderRefresher(cache, clock), WeatherSettingsRepository(database),
            load_news_feeds(NEWS_CONFIG), monotonic=lambda: elapsed,
        )

    refresh = household()
    refresh.run_once()
    good = cache.get_snapshot(*WEATHER_KEY, now=clock())
    assert len(requests) == 1
    refresh.run_once()
    elapsed = 1800
    refresh.run_once()
    refresh.run_once()
    stale = cache.get_snapshot(*WEATHER_KEY, now=clock())
    assert stale["state"] == "stale"
    assert stale["lastError"] == failure
    assert stale["payload"] == good["payload"]
    assert stale["expiresAt"] == good["expiresAt"]
    assert requests[1::2] == [NEWS_URL, NEWS_URL]

    elapsed = 5399
    refresh = household()
    refresh.run_once()
    assert len(requests) == 5 and requests[-1] == NEWS_URL
    # In-memory scanning may add up to a minute; persisted backoff survives restart.
    elapsed += 60
    refresh.run_once()
    recovered = cache.get_snapshot(*WEATHER_KEY, now=clock())
    assert recovered["state"] == "fresh"
    assert recovered["lastError"] is None
    assert recovered["lastSuccessAt"] > good["lastSuccessAt"]


def test_shutdown_after_network_check_skips_pending_household_fetch(tmp_path, monkeypatch):
    database = Database(tmp_path / "homehub.sqlite3")
    run_migrations(database)
    repository = worker.NetworkRepository(database)
    target, *_ = worker.initialize_default_targets(repository)
    stop = Event()
    cache = ProviderCacheRepository(database)
    refresh = HouseholdRefresh(
        ProviderRefresher(cache), WeatherSettingsRepository(database), load_news_feeds("[]")
    )

    def check(*_args):
        stop.set()
        return CheckResult("online", 1, None, worker.utc_timestamp())

    def unexpected_fetch(*_args, **_kwargs):
        pytest.fail("No household fetch should start after shutdown")

    monkeypatch.setattr(provider_refresh, "fetch_http", unexpected_fetch)
    worker.MonitorWorker(repository, checker=check, household_refresh=refresh).run_forever(stop)
    assert repository.get_latest_check(target["id"])["status"] == "online"


def test_second_cli_worker_cannot_start_for_the_same_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(worker.signal, "signal", lambda *_args: None)
    with (tmp_path / "homehub.sqlite3.worker.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        with pytest.raises(SystemExit) as error:
            worker.main(["--database", str(tmp_path / "homehub.sqlite3")])
    assert error.value.code == 2
    assert "a monitor worker is already running" in capsys.readouterr().err
