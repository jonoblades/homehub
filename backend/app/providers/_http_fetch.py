import ipaddress
import socket
import sys
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


_GLOBAL_UNICAST = ipaddress.IPv6Network("2000::/3")


class UnsafeDestination(OSError):
    pass


def _is_public(host):
    ip = ipaddress.ip_address(host)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    if ip.version == 6:
        return ip.scope_id is None and ip in _GLOBAL_UNICAST and not (ip.sixtofour or ip.teredo)
    return True


def _connect_public(address, timeout, source_address=None):
    results = socket.getaddrinfo(*address, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    if not results or not all(_is_public(sockaddr[0]) for _, _, _, _, sockaddr in results):
        raise UnsafeDestination("DNS returned a non-public destination")
    # Connect to the vetted numeric sockaddr, not the hostname. HTTP Host and TLS
    # certificate verification still use the original hostname.
    for index, (family, kind, protocol, _, sockaddr) in enumerate(results):
        connection = socket.socket(family, kind, protocol)
        try:
            connection.settimeout(timeout)
            if source_address is not None:
                connection.bind(source_address)
            connection.connect(sockaddr)
        except OSError:
            connection.close()
            if index == len(results) - 1:
                raise
        else:
            return connection


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def _fail(code):
    print(code, file=sys.stderr)
    sys.exit(1)


def main():
    url = sys.stdin.buffer.read().decode("utf-8")
    timeout, limit, public_only = map(int, sys.argv[1:])
    handlers = [NoRedirectHandler()]
    if public_only:
        handlers.append(ProxyHandler({}))
        socket.create_connection = _connect_public
    try:
        request = Request(url, headers={"User-Agent": "HomeHub/0.3"})
        with build_opener(*handlers).open(request, timeout=timeout) as response:
            body = response.read(limit + 1)
    except HTTPError as error:
        error.close()
        _fail("rate_limited" if error.code == 429 else "http_error")
    except URLError as error:
        if isinstance(error.reason, UnsafeDestination):
            _fail("unsafe_destination")
        _fail("timeout" if isinstance(error.reason, TimeoutError) else "connection_error")
    except TimeoutError:
        _fail("timeout")
    except (OSError, HTTPException):
        _fail("connection_error")

    if len(body) > limit:
        _fail("response_too_large")
    sys.stdout.buffer.write(body)


if __name__ == "__main__":
    main()
