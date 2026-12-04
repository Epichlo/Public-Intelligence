"""What counts as "on this machine or the local network", and what follows from it.

Two rules hang off one predicate, so they cannot disagree:

- Plain http:// may carry a credential only to a local host (decision D12).
- A local destination is dialled directly, never through an HTTP proxy from the
  environment (decision D21). httpx and urllib both read HTTP_PROXY / HTTPS_PROXY /
  ALL_PROXY and neither bypasses 127.0.0.1 on its own, so on a host behind a
  corporate proxy node -> Ollama and Scheduler -> node went to the proxy: the calls
  broke and the prompts were handed to whoever runs it.

It lives in `pi_shared` because the Node and the Scheduler disagreeing about it fails
silently: one side proxies a prompt the other side was promised stays on the LAN.
Stdlib only, so the stdlib-only scripts can import it too.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import urllib.request
from urllib.parse import urlsplit

# Every public name. The audit branch declares `__all__ = ["host_is_local"]`; this
# list is a superset, so a merge takes this file (docs/MERGE_NOTES.md).
__all__ = ["LocalDirectProxyHandler", "host_is_local", "trust_env_for", "url_is_local"]

# Addresses that cannot leave the machine or the local network. 100.64.0.0/10
# (CGNAT, Tailscale) is deliberately absent -- it routes across networks the operator
# does not own.
_LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)

# A dot-separated run of decimal, octal or hex numbers. getaddrinfo reads these as an
# IPv4 address, never as a name, so they must not reach the single-label rule.
_NUMERIC_HOST = re.compile(r"^(0x[0-9a-f]*|[0-9]+)(\.(0x[0-9a-f]*|[0-9]+))*$")


def host_is_local(host: str) -> bool:
    """Whether `host` names something on this machine or the local network.

    Loopback, RFC1918, ULA and link-local addresses; `localhost`; single-label names
    (docker-compose service names, LAN hostnames); and `.local` (mDNS) names.

    A numeric host is judged as the address it names, never as a name:
    `http://134744072` and `http://0x08080808` are single labels, and getaddrinfo
    resolves both to 8.8.8.8. Anything `inet_aton` parses is the address it parses
    to (so `0x7f000001` is loopback); anything else numeric-looking is refused.

    A non-ASCII host is refused outright. getaddrinfo IDNA-encodes it first, which
    folds fullwidth digits to ASCII and reads U+3002 as a dot: a dot-less host of
    fullwidth digits (U+FF10..U+FF19) is 8.8.8.8 while looking like a single label
    here. Use the punycode form.
    """
    host = host.lower().rstrip(".")
    if not host or not host.isascii():
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            if _NUMERIC_HOST.match(host):
                return False
            return host == "localhost" or "." not in host or host.endswith(".local")
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return any(address in network for network in _LOCAL_NETWORKS)


def url_is_local(url: str) -> bool:
    """`host_is_local` for the host of `url`. A URL with no host is not local."""
    try:
        hostname = urlsplit(url).hostname
    except ValueError:
        return False
    return host_is_local(hostname or "")


def trust_env_for(url: str) -> bool:
    """The `trust_env` an httpx client dialling `url` must be built with (D21).

    False for a local destination, so no HTTP_PROXY / ALL_PROXY from the environment
    can route it; True otherwise, so a remote https Scheduler behind a corporate
    proxy keeps working.
    """
    return not url_is_local(url)


class LocalDirectProxyHandler(urllib.request.ProxyHandler):
    """urllib's `ProxyHandler`, except a local destination is never proxied (D21).

    Proxies still come from the environment, so a remote https URL behind a
    corporate proxy keeps working. One opener built with this handler serves both.
    """

    # `type` shadows the builtin, but it is urllib's own parameter name.
    def proxy_open(self, req: urllib.request.Request, proxy: str, type: str) -> object:  # noqa: A002
        if url_is_local(req.full_url):
            return None  # fall through to the direct handlers
        return super().proxy_open(req, proxy, type)
