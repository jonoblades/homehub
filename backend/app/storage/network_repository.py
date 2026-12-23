import json
import uuid

from app.storage.database import utc_timestamp


class NetworkRepository:
    def __init__(self, database):
        self.database = database

    def create_target(
        self,
        name,
        kind,
        address,
        method,
        interval_seconds,
        timeout_seconds,
        enabled=True,
        target_id=None,
        mac_address=None,
        resolved_ip=None,
        last_resolved_at=None,
        resolution_status=None,
        availability_rule="any",
        check_definitions=None,
    ):
        target_id = target_id or str(uuid.uuid4())
        timestamp = utc_timestamp()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    """
                    INSERT INTO monitor_targets (
                        id, name, kind, address, method, interval_seconds,
                        timeout_seconds, enabled, created_at, updated_at,
                        mac_address, resolved_ip, last_resolved_at,
                        resolution_status, availability_rule
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        target_id,
                        name,
                        kind,
                        address,
                        method,
                        interval_seconds,
                        timeout_seconds,
                        1 if enabled else 0,
                        timestamp,
                        timestamp,
                        mac_address,
                        resolved_ip,
                        last_resolved_at,
                        resolution_status,
                        availability_rule,
                    ),
                )
                if check_definitions is None:
                    check_definitions = [
                        {
                            "type": method,
                            "enabled": True,
                            "order": 0,
                            "timeout_seconds": timeout_seconds,
                            "config": {},
                            "legacy": True,
                        }
                    ]
                self._insert_target_checks(
                    connection,
                    target_id,
                    check_definitions,
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_target(target_id)

    def get_target(self, target_id):
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM monitor_targets WHERE id = ?", (target_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_targets(self):
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM monitor_targets ORDER BY created_at, id"
            ).fetchall()
        return [dict(row) for row in rows]

    def update_target(self, target_id, **changes):
        check_definitions = changes.pop("check_definitions", None)
        allowed = {
            "name",
            "kind",
            "address",
            "method",
            "interval_seconds",
            "timeout_seconds",
            "enabled",
            "mac_address",
            "resolved_ip",
            "last_resolved_at",
            "resolution_status",
            "availability_rule",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"Unsupported target fields: {', '.join(sorted(unknown))}")
        if not changes and check_definitions is None:
            return self.get_target(target_id)

        if "enabled" in changes:
            changes["enabled"] = 1 if changes["enabled"] else 0
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if changes:
                    assignments = ", ".join(
                        f"{field} = ?" for field in changes
                    )
                    values = list(changes.values())
                    values.extend([utc_timestamp(), target_id])
                    cursor = connection.execute(
                        f"UPDATE monitor_targets SET {assignments}, updated_at = ? "
                        "WHERE id = ?",
                        values,
                    )
                    if cursor.rowcount == 0:
                        connection.rollback()
                        return None
                else:
                    exists = connection.execute(
                        "SELECT 1 FROM monitor_targets WHERE id = ?",
                        (target_id,),
                    ).fetchone()
                    if not exists:
                        connection.rollback()
                        return None

                if check_definitions is not None:
                    connection.execute(
                        "DELETE FROM monitor_target_checks WHERE target_id = ?",
                        (target_id,),
                    )
                    self._insert_target_checks(
                        connection,
                        target_id,
                        check_definitions,
                    )
                elif {"address", "method", "timeout_seconds"} & changes.keys():
                    self._sync_legacy_check(connection, target_id)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_target(target_id)

    def list_target_checks(self, target_id):
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT id, type, enabled, check_order, timeout_seconds,
                       config_json, legacy
                FROM monitor_target_checks
                WHERE target_id = ?
                ORDER BY check_order, id
                """,
                (target_id,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "type": row["type"],
                "enabled": bool(row["enabled"]),
                "order": row["check_order"],
                "timeout_seconds": row["timeout_seconds"],
                "config": json.loads(row["config_json"]),
                "legacy": bool(row["legacy"]),
            }
            for row in rows
        ]

    @staticmethod
    def _insert_target_checks(connection, target_id, check_definitions):
        for check in check_definitions:
            connection.execute(
                """
                INSERT INTO monitor_target_checks (
                    target_id, type, enabled, check_order, timeout_seconds,
                    config_json, legacy
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    target_id,
                    check["type"],
                    1 if check["enabled"] else 0,
                    check["order"],
                    check["timeout_seconds"],
                    json.dumps(
                        check["config"],
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                    1 if check.get("legacy", False) else 0,
                ),
            )

    @staticmethod
    def _sync_legacy_check(connection, target_id):
        row = connection.execute(
            """
            SELECT id FROM monitor_target_checks
            WHERE target_id = ? AND legacy = 1
            ORDER BY check_order, id
            LIMIT 1
            """,
            (target_id,),
        ).fetchone()
        count = connection.execute(
            """
            SELECT COUNT(*) FROM monitor_target_checks
            WHERE target_id = ? AND legacy = 1
            """,
            (target_id,),
        ).fetchone()[0]
        if row is None or count != 1:
            return

        target = connection.execute(
            "SELECT address, method, timeout_seconds FROM monitor_targets WHERE id = ?",
            (target_id,),
        ).fetchone()
        connection.execute(
            """
            UPDATE monitor_target_checks
            SET type = ?, timeout_seconds = ?, config_json = '{}', check_order = 0
            WHERE id = ?
            """,
            (target["method"], target["timeout_seconds"], row["id"]),
        )

    # Worker writes are conditional on the address/MAC the worker read, so a
    # concurrent user edit always wins over a stale discovery result.
    def record_learned_mac(
        self,
        target_id,
        expected_address,
        mac_address,
        resolved_ip,
        last_resolved_at,
    ):
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE monitor_targets
                SET mac_address = ?, resolved_ip = ?, last_resolved_at = ?,
                    resolution_status = 'resolved'
                WHERE id = ? AND address = ? AND mac_address IS NULL
                """,
                (mac_address, resolved_ip, last_resolved_at, target_id, expected_address),
            )
        return cursor.rowcount > 0

    def update_resolution(
        self,
        target_id,
        expected_address,
        expected_mac,
        address,
        resolved_ip,
        last_resolved_at,
    ):
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE monitor_targets
                SET address = ?, resolved_ip = ?, last_resolved_at = ?,
                    resolution_status = 'resolved'
                WHERE id = ? AND address = ? AND mac_address = ?
                """,
                (
                    address,
                    resolved_ip,
                    last_resolved_at,
                    target_id,
                    expected_address,
                    expected_mac,
                ),
            )
        return cursor.rowcount > 0

    def set_resolution_status(
        self,
        target_id,
        expected_address,
        expected_mac,
        resolution_status,
    ):
        if resolution_status not in {"unresolved", "stale"}:
            raise ValueError("resolution_status must be unresolved or stale")
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE monitor_targets
                SET resolution_status = ?
                WHERE id = ? AND address = ? AND mac_address IS ?
                """,
                (resolution_status, target_id, expected_address, expected_mac),
            )
        return cursor.rowcount > 0

    def delete_target(self, target_id):
        with self.database.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM monitor_targets WHERE id = ?", (target_id,)
            )
            return cursor.rowcount > 0

    def record_check(
        self,
        target_id,
        status,
        checked_at,
        latency_ms=None,
        error_code=None,
    ):
        with self.database.connect() as connection:
            check_definition_id = self._legacy_check_id(connection, target_id)
            cursor = connection.execute(
                """
                INSERT INTO monitor_checks (
                    target_id, checked_at, status, latency_ms, error_code,
                    check_definition_id
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    target_id,
                    checked_at,
                    status,
                    latency_ms,
                    error_code,
                    check_definition_id,
                ),
            )
            return cursor.lastrowid

    def record_check_with_transition(
        self,
        target_id,
        status,
        checked_at,
        latency_ms=None,
        error_code=None,
    ):
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                check_definition_id = self._legacy_check_id(connection, target_id)
                previous = connection.execute(
                    """
                    SELECT status FROM monitor_checks
                    WHERE target_id = ?
                    ORDER BY checked_at DESC, id DESC
                    LIMIT 1
                    """,
                    (target_id,),
                ).fetchone()
                previous_status = previous["status"] if previous else "unknown"
                cursor = connection.execute(
                    """
                    INSERT INTO monitor_checks (
                        target_id, checked_at, status, latency_ms, error_code,
                        check_definition_id
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        target_id,
                        checked_at,
                        status,
                        latency_ms,
                        error_code,
                        check_definition_id,
                    ),
                )
                if previous_status != status:
                    connection.execute(
                        """
                        INSERT INTO monitor_events (
                            target_id, occurred_at, from_status, to_status
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (target_id, checked_at, previous_status, status),
                    )
                connection.commit()
                return cursor.lastrowid
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _legacy_check_id(connection, target_id):
        row = connection.execute(
            """
            SELECT id FROM monitor_target_checks
            WHERE target_id = ? AND legacy = 1
            ORDER BY check_order, id
            LIMIT 1
            """,
            (target_id,),
        ).fetchone()
        return row["id"] if row else None

    def get_latest_check(self, target_id):
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM monitor_checks
                WHERE target_id = ?
                ORDER BY checked_at DESC, id DESC
                LIMIT 1
                """,
                (target_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_last_successful_check(self, target_id):
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM monitor_checks
                WHERE target_id = ? AND status = 'online'
                ORDER BY checked_at DESC, id DESC
                LIMIT 1
                """,
                (target_id,),
            ).fetchone()
        return dict(row) if row else None

    def record_event(
        self,
        target_id,
        occurred_at,
        from_status,
        to_status,
    ):
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO monitor_events (
                    target_id, occurred_at, from_status, to_status
                ) VALUES (?, ?, ?, ?)
                """,
                (target_id, occurred_at, from_status, to_status),
            )
            return cursor.lastrowid

    def get_latest_event(self, target_id):
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM monitor_events
                WHERE target_id = ?
                ORDER BY occurred_at DESC, id DESC
                LIMIT 1
                """,
                (target_id,),
            ).fetchone()
        return dict(row) if row else None
