"""Validate addresses before handing them to a browser or reading a page."""

import ipaddress
import re
import socket
from urllib.parse import urlsplit

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD = "Use an HTTP or HTTPS web address, such as example.com."


def web_url(raw, *, bare=True):
    if (not isinstance(raw, str) or not raw or not raw.isprintable()
            or "\\" in raw or any(c.isspace() for c in raw)):
        raise ValueError(_BAD)
    explicit = raw.lower().startswith(("https://", "http://"))
    if not explicit and not bare:
        raise ValueError(_BAD)
    url = urlsplit(raw if explicit else "https://" + raw)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or "%" in url.netloc or url.netloc.endswith(":") or url.port == 0):
        raise ValueError(_BAD)
    host = url.hostname.encode("idna").decode("ascii").lower().removesuffix(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (len(host) > 253 or any(not _LABEL.fullmatch(label) for label in labels)
                or re.fullmatch(r"(?:0x[0-9a-f]*|[0-9]+)", labels[-1])
                or ("." not in host and host != "localhost" and not explicit)):
            # Reject Chromium's alternative IPv4 forms and ambiguous scheme:port strings.
            raise ValueError(_BAD) from None
    else:
        host = f"[{address}]" if address.version == 6 else str(address)
    netloc = host + (f":{url.port}" if url.port is not None else "")
    return url._replace(netloc=netloc).geturl()


def named_hosts(request):
    """Only complete hosts in the original utterance count, never substrings in paths or query strings."""
    hosts = set()
    for word in request.split():
        raw = word.strip(".,;!?()'\"")
        try:
            hosts.add(urlsplit(web_url(raw)).hostname)
        except ValueError:
            continue
    return hosts


def checked_url(raw, allowed_hosts=(), *, bare=True):
    try:
        url = web_url(raw, bare=bare)
        host = urlsplit(url).hostname
        if host in allowed_hosts:
            return url
        if host in ("localhost", "metadata.google.internal") or host.endswith(".localhost"):
            raise RuntimeError("Name this local host in your request first.")
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            addresses = [ipaddress.ip_address(row[4][0]) for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
    except (ValueError, OSError) as exc:
        raise RuntimeError("Couldn't validate that web address.") from exc
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise RuntimeError("Name this private host in your request first.")
    return url
