from datetime import datetime, timezone

from app.providers.system_metrics import SystemMetricsProvider


class SystemService:
    def __init__(self, provider=None):
        self.provider = provider or SystemMetricsProvider()

    def get_status(self):
        uptime = self._safe_metric("get_uptime")
        cpu_usage = self._safe_metric("get_cpu_usage")
        memory = self._safe_metric("get_memory_usage")

        if not isinstance(memory, dict):
            memory = {
                "totalBytes": None,
                "availableBytes": None,
                "usagePercent": None,
            }

        if uptime is not None:
            uptime = round(float(uptime), 1)

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "uptimeSeconds": uptime,
            "cpu": {"usagePercent": cpu_usage},
            "memory": {
                "totalBytes": memory.get("totalBytes"),
                "availableBytes": memory.get("availableBytes"),
                "usagePercent": memory.get("usagePercent"),
            },
        }

    def _safe_metric(self, method_name):
        try:
            return getattr(self.provider, method_name)()
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            return None
