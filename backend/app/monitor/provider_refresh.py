import json
import logging
import sqlite3
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from functools import partial

from app.providers.external import MAX_RESPONSE_BYTES, ExternalProvider, ProviderError
from app.providers.http_transport import fetch_http
from app.providers.open_meteo import OpenMeteoProvider
from app.providers.rss import RssProvider
from app.storage.database import utc_timestamp
from app.storage.provider_cache_repository import ProviderCacheRepository


logger = logging.getLogger(__name__)
HOUSEHOLD_SCAN_SECONDS = 60


class HouseholdRefresh:
    """Scan persisted schedules at low frequency, attempting at most one job per pass."""

    def __init__(self, refresher, weather_settings, feeds, monotonic=time.monotonic):
        self.refresher = refresher
        self.monotonic = monotonic
        self._jobs = (
            lambda: OpenMeteoProvider(weather_settings.get_settings()),
            *(partial(RssProvider, feed) for feed in feeds),
        )
        self._pending = deque()
        self._next_scan = float("-inf")

    def run_once(self, stop_event=None):
        if not self._pending:
            now = self.monotonic()
            if now < self._next_scan:
                return
            self._next_scan = now + HOUSEHOLD_SCAN_SECONDS
            self._pending.extend(self._jobs)

        while self._pending and (stop_event is None or not stop_event.is_set()):
            make_provider = self._pending.popleft()
            try:
                if self.refresher.refresh_if_due(make_provider()):
                    return
            except sqlite3.Error:
                logger.exception("Could not read or persist a household provider refresh")
                return


class ProviderRefresher:
    """Run one provider attempt when due; called serially by the worker."""

    def __init__(self, repository: ProviderCacheRepository, clock=None):
        self.repository = repository
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def refresh_if_due(self, provider: ExternalProvider) -> bool:
        key = (provider.provider_id, provider.cache_key)
        if any(not isinstance(part, str) or not part.strip() for part in key):
            raise ValueError("Provider ID and cache key must be non-empty strings")
        policy = provider.policy
        attempted_at = utc_timestamp(self.clock())
        state = self.repository.get_refresh_state(*key)
        if state is not None:
            if state["failure_count"]:
                last_attempt = datetime.fromisoformat(
                    state["last_attempt_at"].replace("Z", "+00:00")
                )
                delay = timedelta(seconds=policy.retry_delay(state["failure_count"]))
                due_at = utc_timestamp(last_attempt + delay)
            else:
                due_at = state["expires_at"]
            if attempted_at < due_at:
                return False

        try:
            response = provider.fetch(partial(fetch_http, policy=policy))
            if not isinstance(response, bytes):
                raise ProviderError("invalid_response")
            if len(response) > policy.max_response_bytes:
                raise ProviderError("response_too_large")
            payload = _encode_payload(provider.normalise(response))
        except ProviderError as error:
            logger.warning("Provider %s refresh failed: %s", provider.provider_id, error.code)
            self.repository.record_failure(*key, attempted_at, error.code)
        else:
            fetched_at = self.clock()
            expires_at = fetched_at + timedelta(seconds=policy.interval_seconds)
            self.repository.record_success(
                *key, payload, attempted_at, utc_timestamp(fetched_at), utc_timestamp(expires_at)
            )
        return True


def _encode_payload(payload: dict | list) -> str:
    if not isinstance(payload, (dict, list)):
        raise ProviderError("invalid_payload")
    try:
        encoded = json.dumps(
            payload, allow_nan=False, separators=(",", ":"), ensure_ascii=False
        )
        size = len(encoded.encode("utf-8"))
    except (TypeError, ValueError, RecursionError) as error:
        raise ProviderError("invalid_payload") from error
    if size > MAX_RESPONSE_BYTES:
        raise ProviderError("payload_too_large")
    return encoded
