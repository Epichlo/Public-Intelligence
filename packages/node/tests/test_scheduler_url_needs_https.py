"""A remote Scheduler must be reached over HTTPS (decision D12, M-70bfa11d56).

The node sends its own credential (X-Node-Credential) and the fleet token to the
Scheduler on every request. Over http:// to a public host a passive observer reads
both. Plain http stays allowed only where the path cannot leave the machine or the
local network: loopback, RFC1918, ULA, link-local, `localhost`, single-label names
(docker-compose service names) and `.local` names.
"""

import pytest
from pydantic import ValidationError

from node.core.configuration import Settings

ALLOWED = [
    "http://localhost:8000",
    "http://LOCALHOST:8000/",
    "http://127.0.0.1:8000",
    "http://127.8.9.10",
    "http://[::1]:8000",
    "http://10.0.0.5:8000",
    "http://172.16.0.1",
    "http://172.31.255.255",
    "http://192.168.1.20:8000",
    "http://169.254.10.10",
    "http://[fd12:3456::1]:8000",
    "http://[fe80::1]:8000",
    "http://scheduler:8000",
    "http://scheduler.:8000",
    "http://gpu-box.local:8000",
    "https://scheduler.example.com",
    "https://203.0.113.7:8443",
    "  https://scheduler.example.com  ",
    # Numeric forms inet_aton accepts are judged as the address they name, so a
    # loopback spelled in hex or octal stays loopback.
    "http://0x7f000001:8000",
    "http://2130706433:8000",
    "http://0177.0.0.1:8000",
    "http://10.1:8000",
]

REFUSED = [
    "http://scheduler.example.com",
    "http://scheduler.example.com:8000",
    "http://203.0.113.7:8000",
    "http://8.8.8.8",
    "http://172.32.0.1",
    "http://100.64.0.1",
    "http://[2001:db8::1]:8000",
    "http://local.example.com",
    "http://user:pw@scheduler.example.com",
    "http://",
    # The verifier's D12 bypass: dot-less numeric hosts were taken for single-label
    # names, and getaddrinfo resolves both of these to 8.8.8.8.
    "http://134744072",
    "http://0x08080808",
    "http://0x08080808:8000",
    "http://010.010.010.010",
    "http://0x8.0x8.0x8.0x8",
    "http://8.526344",
    # Numeric-looking but outside what inet_aton accepts: never a hostname either.
    "http://4294967296",
    "http://0x",
    # Non-ASCII hosts. getaddrinfo IDNA-encodes them first, which NFKC-folds fullwidth
    # digits (U+FF10..) to ASCII and reads U+3002 as a dot: the first two are 8.8.8.8,
    # yet a dot-less non-ASCII host looked like a single-label LAN name.
    "http://\uff11\uff13\uff14\uff17\uff14\uff14\uff10\uff17\uff12",
    "http://8\u30028\u30028\u30028",
    "http://\u0661\u0663\u0664",
    "http://b\u00fccher:8000",
]


@pytest.mark.parametrize("url", ALLOWED)
def test_private_or_https_scheduler_urls_validate(url: str) -> None:
    assert Settings(scheduler_url=url).scheduler_url == url.strip()


@pytest.mark.parametrize("url", REFUSED)
def test_plain_http_to_a_public_scheduler_is_refused(url: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(scheduler_url=url)
    assert "https" in str(excinfo.value).lower()


def test_the_default_and_the_compose_url_validate() -> None:
    assert Settings().scheduler_url == "http://localhost:8000"
    assert Settings(scheduler_url="http://scheduler:8000").scheduler_url


def test_ollama_host_is_not_affected() -> None:
    """Ollama receives no credential; D12 is about where the node's secrets go."""
    assert Settings(ollama_host="http://ollama.example.com:11434").ollama_host
