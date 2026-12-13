"""Fetching addresses that came from documents or the web, without letting them reach this machine or its network.

`get` resolves the host once, refuses unless every address is public (`is_global`: no loopback, private, carrier-grade
NAT, link-local, cloud metadata or reserved range), and then connects to that very address while still sending the
real host name (Host header and TLS name check), so a DNS answer that changes between the check and the connection
cannot slip an internal address in. Redirects are not followed here: callers follow them by hand, each through `get`.
"""
import ipaddress
import socket
from urllib.parse import urlparse

import requests
import urllib3
from requests.structures import CaseInsensitiveDict
from requests.utils import get_encoding_from_headers


class Blocked(requests.RequestException):
    """The address is not public."""


def public_address(host):
    """One public IP address for `host`, or raise Blocked."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError) as error:
        raise Blocked(f"could not find {host}") from error
    addresses = [ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in infos]
    if not addresses or not all(a.is_global for a in addresses):
        raise Blocked("only public web addresses can be read")
    return str(addresses[0])


def is_public(url):
    try:
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        public_address(parts.hostname)
        return True
    except (Blocked, ValueError):
        return False


class _Response:
    """The few parts of a requests.Response the fetchers use."""

    def __init__(self, raw):
        self._raw = raw
        self.status_code = raw.status
        self.headers = CaseInsensitiveDict(raw.headers)
        self.encoding = get_encoding_from_headers(self.headers)

    def iter_content(self, size=65536):
        try:
            yield from self._raw.stream(size)
        except urllib3.exceptions.HTTPError as error:
            raise requests.RequestException(str(error)) from error

    def close(self):
        self._raw.release_conn()


def get(url, headers=None, timeout=30, **_requests_options):
    """GET a public http(s) address, connecting to the address that was checked. Never follows redirects."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Blocked("only http and https addresses can be read")
    address = public_address(parts.hostname)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    host_header = parts.hostname if parts.port is None else f"{parts.hostname}:{parts.port}"
    if parts.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(address, port, server_hostname=parts.hostname, assert_hostname=parts.hostname,
                                           cert_reqs="CERT_REQUIRED", timeout=timeout, retries=False)
    else:
        pool = urllib3.HTTPConnectionPool(address, port, timeout=timeout, retries=False)
    try:
        raw = pool.urlopen("GET", path, headers={**(headers or {}), "Host": host_header}, redirect=False,
                           preload_content=False, assert_same_host=False)
    except urllib3.exceptions.HTTPError as error:
        raise requests.RequestException(str(error)) from error
    return _Response(raw)
