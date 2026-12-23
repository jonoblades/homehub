import json
from datetime import datetime, timedelta, timezone

import pytest

from app.monitor.provider_refresh import ProviderRefresher
from app.providers.external import (
    MAX_RESPONSE_BYTES,
    RSS_REFRESH_POLICY,
    RUGBY_REFRESH_POLICY,
    WEATHER_REFRESH_POLICY,
    ProviderError,
    RefreshPolicy,
)
from app.storage.database import Database, run_migrations
from app.storage.provider_cache_repository import ProviderCacheRepository


START = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)


class FixtureProvider:
    policy = WEATHER_REFRESH_POLICY

    def __init__(self, provider_id="test", cache_key="one", body=b'{"value": 7}'):
        self.provider_id = provider_id
        self.cache_key = cache_key
        self.body = body
        self.error = None
        self.attempts = 0

    def fetch(self, fetch_http):
        self.attempts += 1
        if self.error is not None:
            raise self.error
        return self.body

    def normalise(self, response):
        try:
            return json.loads(response)
        except json.JSONDecodeError as error:
            raise ProviderError("invalid_response") from error


@pytest.fixture
def cache(tmp_path):
    database = Database(tmp_path / "cache.sqlite3")
    run_migrations(database)
    return ProviderCacheRepository(database)


def test_snapshot_miss_hit_and_expiry(cache):
    provider = FixtureProvider()
    now = START.astimezone(timezone(timedelta(hours=2)))
    refresher = ProviderRefresher(cache, clock=lambda: now)

    def snapshot():
        return cache.get_snapshot("test", "one", now=now)

    assert snapshot() == {
        "providerId": "test",
        "cacheKey": "one",
        "state": "unavailable",
        "payload": None,
        "lastSuccessAt": None,
        "lastAttemptAt": None,
        "expiresAt": None,
        "lastError": None,
    }
    assert provider.attempts == 0

    assert refresher.refresh_if_due(provider)
    assert snapshot() == {
        "providerId": "test",
        "cacheKey": "one",
        "state": "fresh",
        "payload": {"value": 7},
        "lastSuccessAt": "2026-12-23T12:00:00Z",
        "lastAttemptAt": "2026-12-23T12:00:00Z",
        "expiresAt": "2026-12-23T12:30:00Z",
        "lastError": None,
    }
    now += timedelta(minutes=30, seconds=-1)
    assert not refresher.refresh_if_due(provider)
    assert snapshot()["state"] == "fresh"
    assert provider.attempts == 1

    now += timedelta(seconds=1)
    assert snapshot()["state"] == "stale"
    assert snapshot()["payload"] == {"value": 7}
    assert refresher.refresh_if_due(provider)
    assert provider.attempts == 2
    assert snapshot()["state"] == "fresh"


def test_failures_preserve_last_good_payload_and_backoff_survives_restart(cache, caplog):
    provider = FixtureProvider()
    now = START
    refresher = ProviderRefresher(cache, clock=lambda: now)
    assert refresher.refresh_if_due(provider)

    now += timedelta(minutes=30)
    provider.error = ProviderError("timeout")
    assert refresher.refresh_if_due(provider)
    assert "Provider test refresh failed: timeout" in caplog.text
    assert cache.get_snapshot("test", "one", now=now) == {
        "providerId": "test",
        "cacheKey": "one",
        "state": "stale",
        "payload": {"value": 7},
        "lastSuccessAt": "2026-12-23T12:00:00Z",
        "lastAttemptAt": "2026-12-23T12:30:00Z",
        "expiresAt": "2026-12-23T12:30:00Z",
        "lastError": "timeout",
    }
    restarted = ProviderRefresher(ProviderCacheRepository(cache.database), clock=lambda: now)
    now += timedelta(minutes=59)
    assert not restarted.refresh_if_due(provider)
    assert provider.attempts == 2
    now += timedelta(minutes=1)
    assert restarted.refresh_if_due(provider)

    now += timedelta(minutes=119)
    provider.error = None
    provider.body = b"[]"
    assert not restarted.refresh_if_due(provider)
    now += timedelta(minutes=1)
    assert restarted.refresh_if_due(provider)
    snapshot = cache.get_snapshot("test", "one", now=now)
    assert snapshot["state"] == "fresh"
    assert snapshot["payload"] == []
    assert snapshot["lastError"] is None

    now += timedelta(minutes=30)
    provider.error = ProviderError("rate_limited")
    assert restarted.refresh_if_due(provider)
    now += timedelta(hours=1)
    assert restarted.refresh_if_due(provider)


def test_provider_keys_are_isolated_and_survive_migration_rerun(cache):
    refresher = ProviderRefresher(cache, clock=lambda: START)
    broken = FixtureProvider(body=b"not JSON")
    other_provider = FixtureProvider(provider_id="other", body=b'{"other": true}')
    other_key = FixtureProvider(cache_key="two", body=b'[2]')
    for provider in (broken, other_provider, other_key):
        assert refresher.refresh_if_due(provider)
    run_migrations(cache.database)

    assert cache.get_snapshot("test", "one", now=START) == {
        "providerId": "test",
        "cacheKey": "one",
        "state": "unavailable",
        "payload": None,
        "lastSuccessAt": None,
        "lastAttemptAt": "2026-12-23T12:00:00Z",
        "expiresAt": None,
        "lastError": "invalid_response",
    }
    assert cache.get_snapshot("other", "one", now=START)["payload"] == {"other": True}
    assert cache.get_snapshot("test", "two", now=START)["payload"] == [2]


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (b"null", "invalid_payload"),
        (b"[NaN]", "invalid_payload"),
        (None, "invalid_response"),
        (b"x" * (MAX_RESPONSE_BYTES + 1), "response_too_large"),
    ],
)
def test_unusable_results_are_not_cached(cache, body, error):
    refresher = ProviderRefresher(cache, clock=lambda: START)
    assert refresher.refresh_if_due(FixtureProvider(body=body))
    snapshot = cache.get_snapshot("test", "one", now=START)
    assert (snapshot["state"], snapshot["payload"], snapshot["lastError"]) == (
        "unavailable", None, error
    )


def test_normalised_payload_cannot_expand_past_cache_limit(cache):
    provider = FixtureProvider()
    provider.normalise = lambda response: ["\u00a3" * (MAX_RESPONSE_BYTES // 2)]
    assert ProviderRefresher(cache, clock=lambda: START).refresh_if_due(provider)
    snapshot = cache.get_snapshot("test", "one", now=START)
    assert snapshot["lastError"] == "payload_too_large"
    assert snapshot["payload"] is None


@pytest.mark.parametrize(
    ("policy", "initial_delay"),
    [
        (WEATHER_REFRESH_POLICY, 3600),
        (RSS_REFRESH_POLICY, 3600),
        (RUGBY_REFRESH_POLICY, 43200),
    ],
)
def test_refresh_policy_backs_off_without_exceeding_one_day(policy, initial_delay):
    assert policy.retry_delay(1) == initial_delay
    assert policy.retry_delay(10000) == 86400


@pytest.mark.parametrize(
    "overrides",
    [
        {"interval_seconds": 299},
        {"interval_seconds": 86401},
        {"timeout_seconds": 0},
        {"timeout_seconds": 11},
        {"timeout_seconds": True},
        {"max_response_bytes": 0},
        {"max_response_bytes": MAX_RESPONSE_BYTES + 1},
    ],
)
def test_refresh_policy_rejects_unsafe_limits(overrides):
    with pytest.raises(ValueError):
        RefreshPolicy(**({"interval_seconds": 1800} | overrides))
