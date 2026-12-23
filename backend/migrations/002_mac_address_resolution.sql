ALTER TABLE monitor_targets
    ADD COLUMN address_mode TEXT NOT NULL DEFAULT 'static'
    CHECK (address_mode IN ('static', 'mac'));

ALTER TABLE monitor_targets
    ADD COLUMN mac_address TEXT;

ALTER TABLE monitor_targets
    ADD COLUMN resolved_ip TEXT;

ALTER TABLE monitor_targets
    ADD COLUMN last_resolved_at TEXT;

ALTER TABLE monitor_targets
    ADD COLUMN resolution_status TEXT
    CHECK (
        resolution_status IS NULL
        OR resolution_status IN ('resolved', 'unresolved', 'stale')
    );

CREATE INDEX idx_monitor_targets_enabled_address_mode
    ON monitor_targets(enabled, address_mode);
