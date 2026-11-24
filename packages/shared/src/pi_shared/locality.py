"""Which hosts count as local for plain http:// (decision D12).

Both services judge it: the node refuses a plain-http Scheduler URL off the local
network, and the Scheduler refuses to dial a node's plain-http `/infer` off it. Two
copies of this rule disagreeing would fail silently -- one side would send a
credential the other side's rule says must not travel -- so there is one copy.
"""

import ipaddress
import re
import socket

__all__ = ["host_is_local"]

# Where plain http:// may carry this node's credential (decision D12): addresses that
# cannot leave the machine or the local network. 100.64.0.0/10 (CGNAT, Tailscale) is
# deliberately absent -- it routes across networks the operator does not own.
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
