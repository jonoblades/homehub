import json
from contextlib import closing

from app.storage.database import utc_timestamp


class ProviderCacheRepository:
    def __init__(self, database):
        self.database = database

    def get_snapshot(self, provider_id, cache_key, *, now=None):
        timestamp = utc_timestamp(now)
        with closing(self.database.connect()) as connection:
            row = connection.execute(
                """
                SELECT payload_json, last_success_at, last_attempt_at, expires_at, last_error
                FROM provider_cache WHERE provider_id = ? AND cache_key = ?
                """,
                (provider_id, cache_key),
            ).fetchone()
        payload = None
        state = "unavailable"
        if row is not None and row["payload_json"] is not None:
            payload = json.loads(row["payload_json"])
            state = "fresh" if timestamp < row["expires_at"] else "stale"
        return {
            "providerId": provider_id,
            "cacheKey": cache_key,
            "state": state,
            "payload": payload,
            "lastSuccessAt": row["last_success_at"] if row is not None else None,
            "lastAttemptAt": row["last_attempt_at"] if row is not None else None,
            "expiresAt": row["expires_at"] if row is not None else None,
            "lastError": row["last_error"] if row is not None else None,
        }

    def get_refresh_state(self, provider_id, cache_key):
        with closing(self.database.connect()) as connection:
            return connection.execute(
                """
                SELECT last_attempt_at, expires_at, failure_count
                FROM provider_cache WHERE provider_id = ? AND cache_key = ?
                """,
                (provider_id, cache_key),
            ).fetchone()

    def record_success(
        self, provider_id, cache_key, payload_json, attempted_at, fetched_at, expires_at
    ):
        with closing(self.database.connect()) as connection:
            connection.execute(
                """
                INSERT INTO provider_cache (
                    provider_id, cache_key, payload_json, last_attempt_at,
                    last_success_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider_id, cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    last_attempt_at = excluded.last_attempt_at,
                    last_success_at = excluded.last_success_at,
                    expires_at = excluded.expires_at,
                    last_error = NULL,
                    failure_count = 0
                """,
                (provider_id, cache_key, payload_json, attempted_at, fetched_at, expires_at),
            )

    def record_failure(self, provider_id, cache_key, attempted_at, error_code):
        with closing(self.database.connect()) as connection:
            connection.execute(
                """
                INSERT INTO provider_cache (
                    provider_id, cache_key, last_attempt_at, last_error, failure_count
                ) VALUES (?, ?, ?, ?, 1)
                ON CONFLICT (provider_id, cache_key) DO UPDATE SET
                    last_attempt_at = excluded.last_attempt_at,
                    last_error = excluded.last_error,
                    failure_count = provider_cache.failure_count + 1
                """,
                (provider_id, cache_key, attempted_at, error_code),
            )
