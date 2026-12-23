import time


class SystemMetricsProvider:
    def __init__(
        self,
        uptime_path="/proc/uptime",
        stat_path="/proc/stat",
        meminfo_path="/proc/meminfo",
        cpu_sample_interval=0.1,
    ):
        self.uptime_path = uptime_path
        self.stat_path = stat_path
        self.meminfo_path = meminfo_path
        self.cpu_sample_interval = cpu_sample_interval
        self._previous_cpu_sample = None

    def get_uptime(self):
        try:
            with open(self.uptime_path, "r", encoding="utf-8") as uptime_file:
                parts = uptime_file.read().split()
            if not parts:
                return None
            uptime = float(parts[0])
            return uptime if uptime >= 0 else None
        except (OSError, ValueError, TypeError):
            return None

    def get_cpu_usage(self):
        try:
            current = self._read_cpu_times()
            if self._previous_cpu_sample is None:
                time.sleep(self.cpu_sample_interval)
                self._previous_cpu_sample = current
                current = self._read_cpu_times()

            usage = self._calculate_cpu_usage(
                self._previous_cpu_sample,
                current,
            )
            self._previous_cpu_sample = current
            return usage
        except (OSError, ValueError, TypeError, OverflowError):
            return None

    def get_memory_usage(self):
        values = {}
        unavailable = {
            "totalBytes": None,
            "availableBytes": None,
            "usagePercent": None,
        }
        try:
            with open(self.meminfo_path, "r", encoding="utf-8") as meminfo_file:
                for line in meminfo_file:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].endswith(":"):
                        key = parts[0][:-1]
                        try:
                            values[key] = int(parts[1]) * 1024
                        except ValueError:
                            continue
        except (OSError, UnicodeDecodeError):
            return unavailable

        total = values.get("MemTotal")
        available = values.get("MemAvailable")
        if total is None or available is None or total <= 0:
            return {"totalBytes": None, "availableBytes": None, "usagePercent": None}

        available = min(max(available, 0), total)
        usage = round((total - available) / total * 100.0, 1)
        return {
            "totalBytes": total,
            "availableBytes": available,
            "usagePercent": usage,
        }

    def _read_cpu_times(self):
        with open(self.stat_path, "r", encoding="utf-8") as stat_file:
            for line in stat_file:
                if line.startswith("cpu "):
                    values = line.split()[1:]
                    if len(values) < 4:
                        raise ValueError("Malformed CPU data")
                    ticks = [int(value) for value in values]
                    idle = ticks[3] + (ticks[4] if len(ticks) > 4 else 0)
                    total = sum(ticks)
                    if total <= 0:
                        raise ValueError("Malformed CPU data")
                    return {"idle": idle, "total": total}
        raise ValueError("CPU statistics unavailable")

    @staticmethod
    def _calculate_cpu_usage(previous, current):
        total_delta = current["total"] - previous["total"]
        idle_delta = current["idle"] - previous["idle"]
        if total_delta <= 0:
            return None
        usage = (total_delta - idle_delta) / total_delta * 100.0
        return round(max(0.0, min(100.0, usage)), 1)
