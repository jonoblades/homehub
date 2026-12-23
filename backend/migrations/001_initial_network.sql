CREATE TABLE monitor_targets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    kind TEXT NOT NULL CHECK (kind IN ('internet', 'device')),
    address TEXT NOT NULL CHECK (length(trim(address)) > 0),
    method TEXT NOT NULL CHECK (method IN ('http', 'icmp', 'dns')),
    interval_seconds INTEGER NOT NULL CHECK (interval_seconds >= 1),
    timeout_seconds INTEGER NOT NULL CHECK (timeout_seconds >= 1),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE monitor_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('online', 'offline', 'unknown')),
    latency_ms REAL CHECK (latency_ms IS NULL OR latency_ms >= 0),
    error_code TEXT,
    FOREIGN KEY (target_id) REFERENCES monitor_targets(id) ON DELETE CASCADE
);

CREATE INDEX idx_monitor_checks_target_checked
    ON monitor_checks(target_id, checked_at DESC);

CREATE TABLE monitor_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    from_status TEXT NOT NULL CHECK (from_status IN ('online', 'offline', 'unknown')),
    to_status TEXT NOT NULL CHECK (to_status IN ('online', 'offline', 'unknown')),
    CHECK (from_status != to_status),
    FOREIGN KEY (target_id) REFERENCES monitor_targets(id) ON DELETE CASCADE
);

CREATE INDEX idx_monitor_events_target_occurred
    ON monitor_events(target_id, occurred_at DESC);

CREATE INDEX idx_monitor_events_occurred
    ON monitor_events(occurred_at DESC);
