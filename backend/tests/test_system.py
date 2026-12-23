import json

from app import create_app
from app.providers.system_metrics import SystemMetricsProvider
from app.services.system_service import SystemService


class StubProvider:
    def get_uptime(self):
        return 86400.25

    def get_cpu_usage(self):
        return 12.5

    def get_memory_usage(self):
        return {
            "totalBytes": 536870912,
            "availableBytes": 268435456,
            "usagePercent": 50.0,
        }


def test_system_status_response():
    app = create_app(SystemService(StubProvider()))
    response = app.test_client().get("/api/system/status")

    assert response.status_code == 200
    data = response.get_json()
    assert set(data) == {"timestamp", "uptimeSeconds", "cpu", "memory"}
    assert data["uptimeSeconds"] == 86400.2
    assert data["cpu"]["usagePercent"] == 12.5
    assert data["memory"]["usagePercent"] == 50.0


def test_memory_percentage_calculation(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "MemTotal:       524288 kB\n"
        "MemAvailable:   262144 kB\n",
        encoding="utf-8",
    )
    provider = SystemMetricsProvider(meminfo_path=str(meminfo))

    memory = provider.get_memory_usage()

    assert memory["totalBytes"] == 536870912
    assert memory["availableBytes"] == 268435456
    assert memory["usagePercent"] == 50.0


def test_cpu_percentage_calculation():
    previous = {"idle": 800, "total": 1000}
    current = {"idle": 850, "total": 1100}

    assert SystemMetricsProvider._calculate_cpu_usage(previous, current) == 50.0


def test_missing_and_malformed_system_information(tmp_path):
    missing = tmp_path / "missing"
    provider = SystemMetricsProvider(
        uptime_path=str(missing),
        meminfo_path=str(missing),
        stat_path=str(missing),
    )

    assert SystemService(provider).get_status()["uptimeSeconds"] is None
    assert provider.get_memory_usage()["usagePercent"] is None

    malformed = tmp_path / "uptime"
    malformed.write_text("not-a-number\n", encoding="utf-8")
    malformed_provider = SystemMetricsProvider(uptime_path=str(malformed))
    assert SystemService(malformed_provider).get_status()["uptimeSeconds"] is None


def test_provider_exception_returns_null_metrics():
    class BrokenProvider:
        def get_uptime(self):
            raise RuntimeError("unexpected")

        def get_cpu_usage(self):
            raise RuntimeError("unexpected")

        def get_memory_usage(self):
            raise RuntimeError("unexpected")

    data = SystemService(BrokenProvider()).get_status()

    assert data["uptimeSeconds"] is None
    assert data["cpu"]["usagePercent"] is None
    assert data["memory"]["usagePercent"] is None
