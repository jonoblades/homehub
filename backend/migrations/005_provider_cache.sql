CREATE TABLE provider_cache (
    provider_id TEXT NOT NULL CHECK (length(provider_id) > 0),
    cache_key TEXT NOT NULL CHECK (length(cache_key) > 0),
    payload_json TEXT,
    last_success_at TEXT,
    last_attempt_at TEXT NOT NULL,
    expires_at TEXT,
    last_error TEXT,
    failure_count INTEGER NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
    PRIMARY KEY (provider_id, cache_key),
    CHECK (
        (payload_json IS NULL AND last_success_at IS NULL AND expires_at IS NULL)
        OR
        (payload_json IS NOT NULL AND last_success_at IS NOT NULL AND expires_at IS NOT NULL)
    ),
    CHECK (
        (last_error IS NULL AND failure_count = 0 AND payload_json IS NOT NULL)
        OR
        (last_error IS NOT NULL AND failure_count > 0)
    )
);
