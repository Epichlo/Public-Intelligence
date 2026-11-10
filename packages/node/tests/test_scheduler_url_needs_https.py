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
