-- Devices are now configured by IP address; the MAC address is learned by the
-- worker. Convert targets created with manual MAC entry (migration 002).
UPDATE monitor_targets
SET address = resolved_ip
WHERE address_mode = 'mac' AND resolved_ip IS NOT NULL;

-- A MAC-only target without a known IP cannot be checked; keep it for the user
-- to edit, but stop monitoring it until an IP address is entered.
UPDATE monitor_targets
SET enabled = 0, resolution_status = 'unresolved'
WHERE address_mode = 'mac' AND resolved_ip IS NULL;

DROP INDEX idx_monitor_targets_enabled_address_mode;

ALTER TABLE monitor_targets DROP COLUMN address_mode;
