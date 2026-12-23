import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from app.providers.external import ProviderError, RefreshPolicy


_FETCH_SCRIPT = Path(__file__).with_name("_http_fetch.py")
_TRANSPORT_ERRORS = {
    b"timeout": "timeout",
    b"connection_error": "connection_error",
    b"http_error": "http_error",
    b"rate_limited": "rate_limited",
    b"response_too_large": "response_too_large",
    b"unsafe_destination": "unsafe_destination",
}


def fetch_http(url: str, *, policy: RefreshPolicy) -> bytes:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise ProviderError("invalid_url") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or (port is not None and port == 0)
        or len(url) > 2048
        or any(character.isspace() or ord(character) < 32 for character in url)
    ):
        raise ProviderError("invalid_url")

    # The subprocess deadline covers DNS, connection and slow body reads.
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(_FETCH_SCRIPT),
                str(policy.timeout_seconds),
                str(policy.max_response_bytes),
                str(int(policy.public_only)),
            ],
            input=url.encode("utf-8"),
            capture_output=True,
            timeout=policy.timeout_seconds,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ProviderError("timeout") from error
    except OSError as error:
        raise ProviderError("transport_error") from error
    if completed.returncode != 0:
        code = _TRANSPORT_ERRORS.get(completed.stderr.strip(), "transport_error")
        raise ProviderError(code)
    return completed.stdout
