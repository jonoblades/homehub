import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


MIN_REFRESH_SECONDS = 5 * 60
MAX_REFRESH_SECONDS = 24 * 60 * 60
MAX_RESPONSE_BYTES = 256 * 1024


@dataclass(frozen=True)
class RefreshPolicy:
    interval_seconds: int
    timeout_seconds: int = 5
    max_response_bytes: int = MAX_RESPONSE_BYTES
    public_only: bool = False

    def __post_init__(self):
        bounds = (
            ("interval_seconds", MIN_REFRESH_SECONDS, MAX_REFRESH_SECONDS),
            ("timeout_seconds", 1, 10),
            ("max_response_bytes", 1, MAX_RESPONSE_BYTES),
        )
        for field, minimum, maximum in bounds:
            value = getattr(self, field)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{field} must be an integer from {minimum} to {maximum}")
        if type(self.public_only) is not bool:
            raise ValueError("public_only must be a boolean")

    def retry_delay(self, failure_count: int) -> int:
        return min(MAX_REFRESH_SECONDS, self.interval_seconds * 2 ** min(failure_count, 9))


WEATHER_REFRESH_POLICY = RefreshPolicy(30 * 60)
RSS_REFRESH_POLICY = RefreshPolicy(30 * 60, public_only=True)
RUGBY_REFRESH_POLICY = RefreshPolicy(6 * 60 * 60)


class ProviderError(Exception):
    """An expected failure with a static, safe-to-publish error code."""

    def __init__(self, code: str):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code):
            raise ValueError("Provider errors require a lowercase machine-readable code")
        self.code = code
        super().__init__(code)


class ExternalProvider(Protocol):
    provider_id: str
    cache_key: str
    policy: RefreshPolicy

    def fetch(self, fetch_http: Callable[[str], bytes]) -> bytes:
        """Fetch one resource through the policy-bound transport."""
        ...

    def normalise(self, response: bytes) -> dict | list:
        """Parse into a JSON object or array, or raise ProviderError."""
        ...
