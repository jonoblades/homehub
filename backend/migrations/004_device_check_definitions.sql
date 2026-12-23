ALTER TABLE monitor_targets
    ADD COLUMN availability_rule TEXT NOT NULL DEFAULT 'any'
    CHECK (availability_rule IN ('any', 'all'));

CREATE TABLE monitor_target_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('icmp', 'tcp', 'http', 'dns')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    check_order INTEGER NOT NULL CHECK (check_order >= 0),
    -- Legacy definitions preserve target values; new definitions are capped at 60s.
    timeout_seconds INTEGER NOT NULL CHECK (
        timeout_seconds >= 1 AND (timeout_seconds <= 60 OR legacy = 1)
    ),
    config_json TEXT NOT NULL DEFAULT '{}'
        CHECK (length(config_json) <= 4096),
    legacy INTEGER NOT NULL DEFAULT 0 CHECK (legacy IN (0, 1)),
    FOREIGN KEY (target_id) REFERENCES monitor_targets(id) ON DELETE CASCADE,
    UNIQUE (target_id, check_order)
);

CREATE INDEX idx_monitor_target_checks_target_order
    ON monitor_target_checks(target_id, check_order);

INSERT INTO monitor_target_checks (
    target_id, type, enabled, check_order, timeout_seconds, config_json, legacy
)
SELECT id, method, 1, 0, timeout_seconds, '{}', 1
FROM monitor_targets;

ALTER TABLE monitor_checks
    ADD COLUMN check_definition_id INTEGER
    REFERENCES monitor_target_checks(id) ON DELETE SET NULL;

UPDATE monitor_checks
SET check_definition_id = (
    SELECT id
    FROM monitor_target_checks
    WHERE monitor_target_checks.target_id = monitor_checks.target_id
      AND monitor_target_checks.legacy = 1
    LIMIT 1
);

CREATE INDEX idx_monitor_checks_definition_checked
    ON monitor_checks(check_definition_id, checked_at DESC);
