"""Fetch web pages safely. Standard library only.

Safety rules (this code may run on behalf of an AI assistant that reads untrusted text):
  * only http and https
  * refuse addresses on private or local networks (localhost, 192.168.x.x, cloud metadata...),
    checked for the first request and for every redirect
  * limited size, time and number of redirects
  * obey robots.txt unless the caller says otherwise

Limit: the address is checked before connecting and the connection looks it up again, so a hostile
DNS server could still change its answer in between. Do not point this at untrusted DNS.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import urllib.error
import urllib.request
import urllib.robotparser
from dataclasses import dataclass
from urllib.parse import urlparse

from .errors import SourceError

USER_AGENT = "pdf2mcq/0.1 (+https://github.com/hafizabdullahwaseem/pdf2mcq)"
ROBOTS_NAME = "pdf2mcq"
MAX_BYTES = 10 * 1024 * 1024
ROBOTS_MAX_BYTES = 512 * 1024
TIMEOUT = 20
MAX_REDIRECTS = 5


class FetchError(SourceError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class Fetched:
    url: str  # final URL after redirects
    content_type: str
    charset: str | None
    data: bytes


def check_url(url: str, allow_private: bool = False) -> None:
    """Raise FetchError unless this URL is safe to request."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https"):
        raise FetchError(f"Only http and https addresses are supported (got '{parts.scheme or 'none'}').")
    host = parts.hostname
    if not host:
        raise FetchError("That web address has no host name.")
    if allow_private:
        return
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        if _literal_ip(host) is None and _goes_through_proxy(parts.scheme, host):
            return  # behind a proxy the proxy looks names up (and enforces its own rules)
        raise FetchError(f"Could not find the website '{host}'.") from None
    for info in infos:
        ip = _unmap(ipaddress.ip_address(info[4][0].split("%")[0]))
        if not ip.is_global:
            raise FetchError(
                f"Refusing to open '{host}': it points to a private or local network address ({ip}). "
                "Only public websites are allowed."
            )


def _unmap(ip):
    return ip.ipv4_mapped if ip.version == 6 and ip.ipv4_mapped else ip


def _literal_ip(host: str):
    try:
        return _unmap(ipaddress.ip_address(host))
    except ValueError:
        return None


def _goes_through_proxy(scheme: str, host: str) -> bool:
    return bool(urllib.request.getproxies().get(scheme)) and not urllib.request.proxy_bypass(host)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def __init__(self, allow_private: bool):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_url(
    url: str, allow_private: bool = False, max_bytes: int = MAX_BYTES, accept: str | None = None
) -> Fetched:
    check_url(url, allow_private)
    opener = urllib.request.build_opener(_SafeRedirect(allow_private))
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept or "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.8,*/*;q=0.1",
            "Accept-Language": "en,ur;q=0.8",
        },
    )
    too_big = f"That file is larger than {max_bytes // (1024 * 1024) or 1} MB, which is the limit."
    try:
        with opener.open(request, timeout=TIMEOUT) as resp:
            length = resp.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > max_bytes:
                raise FetchError(too_big)
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise FetchError(too_big)
            return Fetched(
                url=resp.geturl(),
                content_type=resp.headers.get_content_type(),
                charset=resp.headers.get_content_charset(),
                data=data,
            )
    except urllib.error.HTTPError as exc:
        raise FetchError(f"The website answered HTTP {exc.code} ({exc.reason}).", status=exc.code) from None
    except urllib.error.URLError as exc:
        raise FetchError(f"Could not reach the website: {exc.reason}") from None
    except TimeoutError:
        raise FetchError("The website took too long to answer.") from None
    except (http.client.HTTPException, OSError) as exc:
        raise FetchError(f"The download failed: {exc}") from None


def robots_allows(url: str, allow_private: bool = False) -> bool:
    """True if the site's robots.txt allows us to read this URL (or has no robots.txt)."""
    parts = urlparse(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        fetched = fetch_url(robots_url, allow_private, ROBOTS_MAX_BYTES, accept="text/plain,*/*;q=0.1")
    except FetchError as exc:
        return exc.status not in (401, 403)  # missing or broken robots.txt means no rules
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(fetched.data.decode(fetched.charset or "utf-8", errors="replace").splitlines())
    return parser.can_fetch(ROBOTS_NAME, url)
