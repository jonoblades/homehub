import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from app.monitor.checks import (
    MAX_INTERVAL_SECONDS,
    MAX_TIMEOUT_SECONDS,
    MIN_INTERVAL_SECONDS,
    CheckConfigurationError,
    validate_check_configuration,
)
from app.monitor.address_resolver import target_ipv4


FRESHNESS_TOLERANCE_SECONDS = 30
READ_ONLY_DEVICE_FIELDS = {"macAddress", "resolvedIp", "resolutionStatus", "lastResolvedAt"}
MAX_DEVICE_CHECKS = 8
MAX_CHECK_CONFIG_BYTES = 4096
DEFAULT_CHECK_TIMEOUT_SECONDS = 2
SUPPORTED_DEVICE_CHECKS = {"icmp", "tcp", "http"}
MAX_EXPECTED_HTTP_STATUSES = 20


class NetworkValidationError(ValueError):
    def __init__(self, fields):
        self.fields = fields
        super().__init__("Network device validation failed")


class NetworkService:
    def __init__(self, repository, clock=None):
        self.repository = repository
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def get_internet_status(self):
        targets = [
            target
            for target in self.repository.list_targets()
            if target["kind"] == "internet"
        ]
        components = [self._target_status(target) for target in targets]
        http_components = [
            component for component in components if component["method"] == "http"
        ]

        if any(component["status"] == "online" for component in http_components):
            status = "online"
        elif http_components and all(
            component["status"] == "offline" for component in http_components
        ):
            status = "offline"
        elif any(component["status"] == "stale" for component in http_components):
            status = "stale"
        else:
            status = "unknown"

        checked_at = self._latest_timestamp(
            component["checkedAt"] for component in components
        )
        last_success_at = self._latest_timestamp(
            self._last_success_timestamp(target)
            for target in targets
            if target["method"] == "http"
        )
        return {
            "status": status,
            "components": components,
            "checkedAt": checked_at,
            "lastSuccessAt": last_success_at,
            "stale": status == "stale",
        }

    def list_devices(self):
        return [
            self._target_status(target)
            for target in self.repository.list_targets()
            if target["kind"] == "device"
        ]

    def get_device(self, target_id):
        target = self.repository.get_target(target_id)
        if target is None or target["kind"] != "device":
            return None
        return self._target_status(target)

    def create_device(self, payload):
        values = self._validated_device_values(payload, creating=True)
        target = self.repository.create_target(kind="device", **values)
        return self._target_status(target)

    def update_device(self, target_id, payload):
        target = self.repository.get_target(target_id)
        if target is None or target["kind"] != "device":
            return None
        values = self._validated_device_values(
            payload,
            creating=False,
            current=target,
        )
        updated = self.repository.update_target(target_id, **values)
        return self._target_status(updated)

    def delete_device(self, target_id):
        target = self.repository.get_target(target_id)
        if target is None or target["kind"] != "device":
            return False
        return self.repository.delete_target(target_id)

    @staticmethod
    def _validated_device_values(payload, creating, current=None):
        field_names = {
            "name": "name",
            "address": "address",
            "method": "method",
            "intervalSeconds": "interval_seconds",
            "timeoutSeconds": "timeout_seconds",
            "enabled": "enabled",
        }
        extra_fields = {"checks", "availabilityRule"}
        errors = {}
        if not isinstance(payload, dict):
            raise NetworkValidationError({"body": "Must be a JSON object"})

        for field in sorted(set(payload) - set(field_names) - extra_fields):
            errors[field] = (
                "Read-only; learned automatically from the device IP address"
                if field in READ_ONLY_DEVICE_FIELDS
                else "Unknown field"
            )
        if not payload and not creating:
            errors["body"] = "At least one field is required"

        values = {}
        if current is not None:
            values = {
                "name": current["name"],
                "address": current["address"],
                "method": current["method"],
                "intervalSeconds": current["interval_seconds"],
                "timeoutSeconds": current["timeout_seconds"],
                "enabled": bool(current["enabled"]),
            }
        values.update({key: value for key, value in payload.items() if key in field_names})

        checks_provided = "checks" in payload
        if creating and checks_provided and "method" not in values:
            try:
                address_scheme = urlsplit(values.get("address", "")).scheme.lower()
            except (TypeError, ValueError):
                address_scheme = ""
            values["method"] = "http" if address_scheme in {"http", "https"} else "icmp"

        checks = None
        if checks_provided:
            raw_interval = values.get("intervalSeconds", MIN_INTERVAL_SECONDS)
            check_interval = (
                raw_interval
                if isinstance(raw_interval, int)
                and not isinstance(raw_interval, bool)
                and raw_interval >= 1
                else MIN_INTERVAL_SECONDS
            )
            checks, check_errors = NetworkService._validated_checks(
                payload["checks"],
                values.get("address"),
                check_interval,
            )
            errors.update(check_errors)

        if creating and checks_provided and "timeoutSeconds" not in values:
            values["timeoutSeconds"] = (
                checks[0]["timeout_seconds"] if checks else DEFAULT_CHECK_TIMEOUT_SECONDS
            )

        if creating:
            required = {"name", "address", "intervalSeconds"}
            if not checks_provided:
                required |= {"method", "timeoutSeconds"}
            for field in sorted(required - values.keys()):
                errors[field] = "This field is required"

        if creating and checks_provided and "method" not in values:
            values["method"] = "icmp"

        name = values.get("name")
        if "name" in values:
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
                errors["name"] = "Must be a non-empty string of at most 100 characters"
            elif any(ord(character) < 32 for character in name):
                errors["name"] = "Must not contain control characters"
            else:
                values["name"] = name.strip()

        method = values.get("method")
        if "method" in values and (
            not isinstance(method, str) or method not in {"http", "icmp"}
        ):
            errors["method"] = "Must be http or icmp"

        interval = values.get("intervalSeconds")
        if "intervalSeconds" in values and (
            isinstance(interval, bool)
            or not isinstance(interval, int)
            or not MIN_INTERVAL_SECONDS <= interval <= MAX_INTERVAL_SECONDS
        ):
            errors["intervalSeconds"] = (
                f"Must be an integer from {MIN_INTERVAL_SECONDS} "
                f"to {MAX_INTERVAL_SECONDS}"
            )

        timeout = values.get("timeoutSeconds")
        if "timeoutSeconds" in values and (
            isinstance(timeout, bool)
            or not isinstance(timeout, int)
            or not 1 <= timeout <= MAX_TIMEOUT_SECONDS
        ):
            errors["timeoutSeconds"] = (
                f"Must be an integer from 1 to {MAX_TIMEOUT_SECONDS}"
            )

        enabled = values.get("enabled")
        if "enabled" in values and not isinstance(enabled, bool):
            errors["enabled"] = "Must be a boolean"

        availability_rule = (
            payload.get("availabilityRule")
            if "availabilityRule" in payload
            else current["availability_rule"] if current else "any"
        )
        if not isinstance(availability_rule, str) or availability_rule not in {
            "any",
            "all",
        }:
            errors["availabilityRule"] = "Must be any or all"

        if "address" in values and not {
            "method",
            "intervalSeconds",
            "timeoutSeconds",
        } & errors.keys():
            try:
                validate_check_configuration(
                    method,
                    values["address"],
                    timeout,
                    interval,
                )
            except CheckConfigurationError as error:
                errors["address"] = str(error)

        if errors:
            raise NetworkValidationError(errors)

        submitted = (
            values
            if creating
            else {key: values[key] for key in payload if key in field_names}
        )
        result = {
            field_names[field]: submitted[field]
            for field in submitted
            if field in field_names
        }
        if creating or "availabilityRule" in payload:
            result["availability_rule"] = availability_rule
        if checks_provided:
            result["check_definitions"] = checks

        new_ipv4 = target_ipv4(values["method"], values["address"])
        current_ipv4 = (
            target_ipv4(current["method"], current["address"]) if current else None
        )
        # A learned MAC belongs to the IP it was observed at; a different IP is
        # a different device, so the MAC must be learned again.
        if creating or new_ipv4 is None or new_ipv4 != current_ipv4:
            result.update(
                mac_address=None,
                resolved_ip=None,
                last_resolved_at=None,
                resolution_status="unresolved" if new_ipv4 else None,
            )
        return result

    @staticmethod
    def _validated_checks(checks, address, interval_seconds):
        errors = {}
        if not isinstance(checks, list):
            return [], {"checks": "Must be an array"}
        if len(checks) > MAX_DEVICE_CHECKS:
            return [], {"checks": f"Must contain at most {MAX_DEVICE_CHECKS} checks"}

        normalized = []
        definitions = set()
        for index, item in enumerate(checks):
            prefix = f"checks.{index}"
            if not isinstance(item, dict):
                errors[prefix] = "Must be an object"
                continue
            allowed = {"type", "enabled", "timeoutSeconds", "config"}
            for field in sorted(set(item) - allowed):
                errors[f"{prefix}.{field}"] = "Unknown field"

            check_type = item.get("type")
            if (
                not isinstance(check_type, str)
                or check_type not in SUPPORTED_DEVICE_CHECKS
            ):
                errors[f"{prefix}.type"] = "Must be icmp, tcp or http"
                continue

            enabled = item.get("enabled", True)
            if not isinstance(enabled, bool):
                errors[f"{prefix}.enabled"] = "Must be a boolean"
                enabled = True

            timeout = item.get("timeoutSeconds", DEFAULT_CHECK_TIMEOUT_SECONDS)
            if (
                isinstance(timeout, bool)
                or not isinstance(timeout, int)
                or not 1 <= timeout <= MAX_TIMEOUT_SECONDS
            ):
                errors[f"{prefix}.timeoutSeconds"] = (
                    f"Must be an integer from 1 to {MAX_TIMEOUT_SECONDS}"
                )
                timeout = DEFAULT_CHECK_TIMEOUT_SECONDS

            config = item.get("config", {})
            if not isinstance(config, dict):
                errors[f"{prefix}.config"] = "Must be an object"
                continue

            normalized_config = {}
            if check_type == "icmp":
                if config:
                    errors[f"{prefix}.config"] = "ICMP config must be empty"
            elif check_type == "tcp":
                if set(config) != {"port"}:
                    errors[f"{prefix}.config"] = "TCP config must contain only port"
                port = config.get("port")
                if (
                    isinstance(port, bool)
                    or not isinstance(port, int)
                    or not 1 <= port <= 65535
                ):
                    errors[f"{prefix}.config.port"] = (
                        "Must be an integer from 1 to 65535"
                    )
                else:
                    normalized_config = {"port": port}
            else:
                unknown_config = set(config) - {"url", "expectedStatusCodes"}
                for field in sorted(unknown_config):
                    errors[f"{prefix}.config.{field}"] = "Unknown field"
                url = config.get("url")
                if url is None and isinstance(address, str):
                    try:
                        parsed_target = urlsplit(address)
                        if parsed_target.scheme.lower() in {"http", "https"}:
                            url = address
                    except ValueError:
                        pass
                try:
                    validate_check_configuration(
                        "http",
                        url,
                        timeout,
                        interval_seconds,
                    )
                except CheckConfigurationError as error:
                    errors[f"{prefix}.config.url"] = str(error)
                if isinstance(url, str) and isinstance(address, str):
                    try:
                        target_parts = urlsplit(address)
                        target_host = (
                            target_parts.hostname
                            if target_parts.scheme.lower() in {"http", "https"}
                            else address.strip("[]")
                        )
                        configured_host = urlsplit(url).hostname
                    except ValueError:
                        target_host = configured_host = None
                    if (
                        target_host
                        and configured_host
                        and target_host.rstrip(".").casefold()
                        != configured_host.rstrip(".").casefold()
                    ):
                        errors[f"{prefix}.config.url"] = (
                            "Must use the device address host"
                        )

                statuses = config.get("expectedStatusCodes", [200])
                if (
                    not isinstance(statuses, list)
                    or not 1 <= len(statuses) <= MAX_EXPECTED_HTTP_STATUSES
                    or any(
                        isinstance(status, bool)
                        or not isinstance(status, int)
                        or not 100 <= status <= 599
                        for status in statuses
                    )
                    or len(set(statuses)) != len(statuses)
                ):
                    errors[f"{prefix}.config.expectedStatusCodes"] = (
                        f"Must contain 1 to {MAX_EXPECTED_HTTP_STATUSES} unique "
                        "HTTP status codes from 100 to 599"
                    )
                else:
                    normalized_config = {
                        "url": url,
                        "expectedStatusCodes": sorted(statuses),
                    }

            try:
                config_bytes = json.dumps(
                    normalized_config,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
            except (TypeError, ValueError):
                errors[f"{prefix}.config"] = "Must contain JSON-compatible values"
                continue
            if len(config_bytes) > MAX_CHECK_CONFIG_BYTES:
                errors[f"{prefix}.config"] = (
                    f"Must be at most {MAX_CHECK_CONFIG_BYTES} bytes"
                )

            identity = (
                check_type,
                json.dumps(
                    normalized_config,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
            )
            if identity in definitions:
                errors[prefix] = "Duplicate check definition"
            definitions.add(identity)
            normalized.append(
                {
                    "type": check_type,
                    "enabled": enabled,
                    "order": index,
                    "timeout_seconds": timeout,
                    "config": normalized_config,
                    "legacy": False,
                }
            )

        return normalized, errors

    def _target_status(self, target):
        latest = self.repository.get_latest_check(target["id"])
        last_success = self.repository.get_last_successful_check(target["id"])
        check_definitions = self.repository.list_target_checks(target["id"])
        is_stale = latest is not None and not self._is_fresh(latest, target)
        if is_stale:
            status = "stale"
        elif latest is None:
            status = "unknown"
        else:
            status = latest["status"]
        return {
            "id": target["id"],
            "name": target["name"],
            "kind": target["kind"],
            "address": target["address"],
            "macAddress": target["mac_address"],
            "resolvedIp": target["resolved_ip"],
            "resolutionStatus": target["resolution_status"],
            "lastResolvedAt": target["last_resolved_at"],
            "method": target["method"],
            "availabilityRule": target["availability_rule"],
            "checks": [
                {
                    "id": check["id"],
                    "type": check["type"],
                    "enabled": check["enabled"],
                    "order": check["order"],
                    "timeoutSeconds": check["timeout_seconds"],
                    "config": (
                        {
                            "url": target["address"],
                            "expectedStatusCodes": [200],
                        }
                        if check["legacy"] and check["type"] == "http"
                        else check["config"]
                    ),
                }
                for check in check_definitions
            ],
            "enabled": bool(target["enabled"]),
            "intervalSeconds": target["interval_seconds"],
            "timeoutSeconds": target["timeout_seconds"],
            "status": status,
            "latencyMs": latest["latency_ms"] if latest else None,
            "errorCode": latest["error_code"] if latest else None,
            "checkDefinitionId": (
                latest["check_definition_id"] if latest else None
            ),
            "checkedAt": latest["checked_at"] if latest else None,
            "lastSuccessAt": last_success["checked_at"] if last_success else None,
            "stale": is_stale,
        }

    def _is_fresh(self, check, target):
        checked_at = self._parse_timestamp(check["checked_at"])
        now = self.clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        threshold = timedelta(
            seconds=target["interval_seconds"]
            + target["timeout_seconds"]
            + FRESHNESS_TOLERANCE_SECONDS
        )
        return now.astimezone(timezone.utc) - checked_at <= threshold

    def _last_success_timestamp(self, target):
        check = self.repository.get_last_successful_check(target["id"])
        return check["checked_at"] if check else None

    @classmethod
    def _latest_timestamp(cls, values):
        timestamps = [value for value in values if value is not None]
        if not timestamps:
            return None
        return max(timestamps, key=cls._parse_timestamp)

    @staticmethod
    def _parse_timestamp(value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
