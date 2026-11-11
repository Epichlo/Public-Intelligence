"""Configuration management for the Public Intelligence Node."""

import ipaddress
import json
import os
import re
import socket
import sys
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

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


def _host_is_local(host: str) -> bool:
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


def require_https_unless_local(url: str) -> str:
    """Refuse plain http:// to a host off the local network (decision D12).

    The node sends X-Node-Credential and the fleet token to the Scheduler on every
    request; over http:// to a public host a passive observer reads both
    (M-70bfa11d56). There is no opt-out flag.
    """
    parts = urlsplit(url)
    if parts.scheme == "https":
        return url
    if parts.scheme == "http" and _host_is_local(parts.hostname or ""):
        return url
    raise ValueError(
        f"NODE_SCHEDULER_URL {url!r} must use https://: plain http:// is allowed only "
        "for localhost, loopback, private (RFC1918/ULA), link-local, single-label or "
        ".local hosts, because the node sends its credential to this URL "
        "(docs/decisions/D12-https-off-the-local-network.md)."
    )


class Settings(BaseSettings):
    """Configuration settings for the Public Intelligence Node.

    Loads configurations from environment variables prefixed with NODE_
    or from a local .env file.
    """

    # Identity
    node_id: str = Field(
        default="node-local",
        # `env_prefix = "NODE_"` resolves a plain field to NODE_NODE_ID, so the
        # obvious name -- NODE_ID, which BOTH installers write -- bound to nothing.
        # pydantic-settings cannot warn about that: an unmatched variable is
        # indistinguishable from an unrelated one, so a typo'd setting is not an
        # error, it is a default. Every node either installer has ever produced was
        # therefore called `node-local`.
        #
        # Invisible with one node. With two it is a collision: the registry keys on
        # node_id and so does the mesh queryable
        # `public-intelligence/net/{node_id}/infer`, so two hosts would answer the
        # same key and share one registry slot.
        #
        # Both names are accepted rather than renaming the installers' output,
        # because that would leave every already-installed node broken until its
        # owner hand-edited a file, and would leave the obvious name a silent no-op
        # forever. docker-compose.test.yml relies on NODE_NODE_ID and keeps working.
        validation_alias=AliasChoices("NODE_ID", "NODE_NODE_ID"),
        description="Unique identifier for this Node in the network.",
    )
    hostname: str = Field(
        default="localhost",
        description="Publicly accessible hostname or IP of this Node.",
    )
    region: str = Field(
        default="local",
        description="Geographic region where the Node is running.",
    )

    # Scheduler
    scheduler_url: str = Field(
        # 8000, not 8080. 8080 is the NODE's own default port, so the previous
        # default pointed a node at itself -- harmless only because install.sh
        # overwrote it with a URL that did not resolve either (ROADMAP C1).
        default="http://localhost:8000",
        description="Base URL of the Scheduler. Defaults to a Scheduler you run yourself; "
        "see docs/decisions/D6-is-there-a-network.md.",
    )

    # Ollama
    ollama_host: str = Field(
        default="http://localhost:11434",
        description="The host URL of the local Ollama server.",
    )

    # API
    # B104 (bind-all-interfaces) is suppressed on the default below, and that is
    # deliberate, not accidental: the node runs inside a container (see
    # docker-compose.yml, NODE_HOST=0.0.0.0) where loopback would be unreachable
    # through published ports. Operators wanting a specific interface override it
    # via NODE_HOST/HOST.
    #
    # This explanation must not begin with the `nosec` token: bandit parses the
    # words following it as test IDs and warns on each one.
    host: str = Field(
        default="0.0.0.0",  # nosec B104
        validation_alias=AliasChoices("NODE_HOST", "HOST"),
        description="The host interface to bind the FastAPI server to.",
    )
    port: int = Field(
        default=8080,
        validation_alias=AliasChoices("NODE_PORT", "PORT"),
        description="The port to bind the FastAPI server to.",
    )

    # Heartbeat
    heartbeat_interval_seconds: int = Field(
        default=30,
        description="Interval in seconds for sending heartbeats to the Scheduler.",
    )
    registration_retry_max_seconds: float = Field(
        default=60.0,
        description=(
            "Ceiling for the exponential backoff between registration attempts when "
            "the Scheduler is unreachable. The node retries for the life of the "
            "process; this only bounds how long it waits between tries."
        ),
    )

    # Models
    #
    # There is deliberately no setting for *which* models this node hosts. That is
    # not a matter of configuration -- it is whatever Ollama has pulled, read at
    # runtime. A `hosted_models` setting used to live here, documented in
    # .env.example, and was read by no production code at all: an operator who set
    # it got no effect and no warning. See specs/truthful-model-catalogue.md.
    model_refresh_interval_seconds: int = Field(
        default=60,
        description=(
            "How often to re-read Ollama's model list and push it to the Scheduler "
            "if it changed. Also the worst-case staleness after an `ollama pull`/`rm`."
        ),
    )
    completion_cache_ttl_seconds: int = Field(
        default=600,
        description=(
            "Maximum age of a memoized /infer completion; 0 disables the memo. "
            "Bounds how long an HTTP answer can trail an `ollama pull` that "
            "swapped a tag's underlying model."
        ),
    )
    completion_cache_max_bytes: int = Field(
        default=32 * 1024 * 1024,
        description=(
            "Approximate memory budget for the /infer completion memo, across "
            "prompt and completion text. Enforced alongside the 500-entry cap "
            "after every insert; prompts are unbounded in size, so entry count "
            "alone would let a few huge requests pin RAM permanently."
        ),
    )

    # Logging
    log_level: str = Field(
        default="INFO",
        description="The logging level to use (DEBUG, INFO, WARNING, ERROR, CRITICAL).",
    )

    # Environment
    debug: bool = Field(
        default=False,
        description="Enable debug mode for the application.",
    )

    network_auth_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("NODE_NETWORK_AUTH_TOKEN", "NETWORK_AUTH_TOKEN"),
        description=(
            "THIS host's own secret, generated per install. It guards this node's "
            "control API and keys the mesh envelopes this node seals. It is sent to "
            "the Scheduler once, as X-Node-Credential at registration, so the "
            "Scheduler can authenticate to this node and verify its envelopes. "
            "It is not the fleet's admission secret -- see fleet_token (decision D9)."
        ),
    )
    fleet_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("NODE_FLEET_TOKEN", "FLEET_TOKEN"),
        description=(
            "The operator's shared admission secret, sent as X-Network-Auth-Token. "
            "It proves the caller may register at all; it says nothing about which "
            "host this is, and the Scheduler never retains it. Unset falls back to "
            "network_auth_token, which is what every node did before decision D9 and "
            "is still correct against a Scheduler with no fleet token configured."
        ),
    )

    # Zenoh WAN Networking
    zenoh_router_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("NODE_ZENOH_ROUTER_URL", "ZENOH_ROUTER_URL"),
        description="Primary Zenoh WAN router URL (e.g. tcp/router:7447).",
    )
    zenoh_peer_endpoints: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("NODE_ZENOH_PEER_ENDPOINTS", "ZENOH_PEER_ENDPOINTS"),
        description="Additional Zenoh WAN peer endpoints for redundancy.",
    )
    invite_code: str | None = Field(
        default=None,
        validation_alias=AliasChoices("NODE_INVITE_CODE", "INVITE_CODE"),
        description=(
            "Invite code presented at registration (decision D4). The operator "
            "issues one with scripts/mint_invite.py. Unset is fine against a "
            "Scheduler that has issued no codes -- that one registers anyone -- and "
            "is refused with 403 by one that has."
        ),
    )
    bootstrap_routers: list[str] = Field(
        # EMPTY, deliberately. This used to default to
        # `tcp/bootstrap.public-intelligence.net:7447`, a name that is NXDOMAIN --
        # so every installed node spent its startup dialling a host that does not
        # exist, and failed slowly and quietly instead of quickly and clearly.
        #
        # Empty means multicast/gossip scouting only, which is correct for nodes on
        # one network and is the shape of deployment this product is for
        # (docs/decisions/D6-is-there-a-network.md). Defaulting to
        # `tcp/localhost:7447` was considered and rejected: it trades a dead remote
        # name for a dead local port unless the operator also runs a router.
        #
        # Ratcheted by tests/test_installer_defaults.py.
        default_factory=list,
        validation_alias=AliasChoices("NODE_BOOTSTRAP_ROUTERS", "BOOTSTRAP_ROUTERS"),
        description="Zenoh bootstrap routers to dial. Empty means scout the local "
        "network only; set this to reach nodes across networks.",
    )
    zenoh_gossip_scouting: bool = Field(
        default=True,
        validation_alias=AliasChoices("NODE_ZENOH_GOSSIP_SCOUTING", "ZENOH_GOSSIP_SCOUTING"),
        description="Enable/disable Zenoh gossip scouting for dynamic WAN peer join.",
    )
    ollama_request_timeout_seconds: float = Field(
        default=600.0,
        gt=0,
        validation_alias=AliasChoices(
            "NODE_OLLAMA_REQUEST_TIMEOUT_SECONDS", "OLLAMA_REQUEST_TIMEOUT_SECONDS"
        ),
        description=(
            "Upper bound on one Ollama HTTP call. Generous because a large model on "
            "modest hardware is slow, but finite: ollama's default is no timeout, so "
            "a wedged Ollama blocked the node forever."
        ),
    )
    ollama_health_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias=AliasChoices(
            "NODE_OLLAMA_HEALTH_TIMEOUT_SECONDS", "OLLAMA_HEALTH_TIMEOUT_SECONDS"
        ),
        description="How long the Ollama health probe waits before reporting unhealthy.",
    )
    zenoh_connect_timeout_seconds: float = Field(
        default=5.0,
        description="Timeout in seconds for Zenoh peer connection attempts.",
    )
    zenoh_max_retry_interval_seconds: float = Field(
        default=30.0,
        description="Maximum retry interval in seconds for Zenoh reconnects.",
    )
    zenoh_multicast_scouting: bool = Field(
        default=True,
        description="Enable/disable local LAN multicast scouting.",
    )
    # Mirrored by `scheduler.core.config.Settings.cors_allow_origins` -- two FastAPI
    # apps with separate settings classes, so there is no shared module to change.
    # If this field or its validator changes, change that one too.
    cors_allow_origins: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("NODE_CORS_ALLOW_ORIGINS", "CORS_ALLOW_ORIGINS"),
        description=(
            "Browser origins permitted to read this Node's responses cross-origin. "
            "Empty (the default) installs no CORS middleware at all, which is correct "
            "for every deployment today: the dashboard reaches this service through "
            "the website's server-side proxy, never from the browser. "
            "See specs/close-the-open-http-surface.md."
        ),
    )

    model_config = SettingsConfigDict(
        env_prefix="NODE_",
        env_file=(
            None if ("pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ) else ".env"
        ),
        # utf-8-sig, not utf-8: the Windows PowerShell 5.1 installer wrote this
        # file with a UTF-8 BOM, and read as plain utf-8 the first key became
        # "\ufeffNODE_ID", matched nothing, and the node silently registered
        # under its default id. utf-8-sig strips a leading BOM and reads
        # BOM-less files unchanged.
        env_file_encoding="utf-8-sig",
        extra="ignore",
        populate_by_name=True,
    )

    @field_validator("node_id", "hostname", "region")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        """Validate that the string is not empty or pure whitespace."""
        if not v.strip():
            raise ValueError("Value cannot be empty or whitespace.")
        return v.strip()

    @field_validator("scheduler_url", "ollama_host")
    @classmethod
    def validate_urls(cls, v: str) -> str:
        """Validate that the URL starts with http:// or https://."""
        stripped = v.strip()
        if not stripped.startswith(("http://", "https://")):
            raise ValueError("URL must start with http:// or https://")
        return stripped

    @field_validator("scheduler_url")
    @classmethod
    def scheduler_url_needs_https_off_the_local_network(cls, v: str) -> str:
        """The node's credential goes to this URL; see `require_https_unless_local`."""
        return require_https_unless_local(v)

    @field_validator("port")
    @classmethod
    def validate_port(cls, v: int) -> int:
        """Validate that the port is in the valid range."""
        if not (1 <= v <= 65535):
            raise ValueError("Port must be between 1 and 65535 inclusive.")
        return v

    @field_validator("heartbeat_interval_seconds")
    @classmethod
    def validate_heartbeat_interval(cls, v: int) -> int:
        """Validate that the heartbeat interval is in range [1, 300]."""
        if not (1 <= v <= 300):
            raise ValueError("Heartbeat interval must be between 1 and 300 seconds inclusive.")
        return v

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        """Validate that the log level is one of the allowed levels."""
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper_val = v.strip().upper()
        if upper_val not in allowed:
            raise ValueError(f"Log level must be one of {allowed}")
        return upper_val

    @field_validator("registration_retry_max_seconds")
    @classmethod
    def validate_registration_retry_max(cls, v: float) -> float:
        """Validate that the registration backoff ceiling is in range (0, 3600]."""
        if not (0.0 < v <= 3600.0):
            raise ValueError("Registration retry ceiling must be >0 and <=3600 seconds.")
        return v

    @field_validator("model_refresh_interval_seconds")
    @classmethod
    def validate_model_refresh_interval(cls, v: int) -> int:
        """Validate that the model refresh interval is in range [1, 3600]."""
        if not (1 <= v <= 3600):
            raise ValueError("Model refresh interval must be between 1 and 3600 seconds inclusive.")
        return v

    @field_validator("completion_cache_ttl_seconds")
    @classmethod
    def validate_completion_cache_ttl(cls, v: int) -> int:
        """Validate that the completion memo TTL is in range [0, 86400]."""
        if not (0 <= v <= 86400):
            raise ValueError("Completion cache TTL must be between 0 and 86400 seconds inclusive.")
        return v

    @field_validator("completion_cache_max_bytes")
    @classmethod
    def validate_completion_cache_max_bytes(cls, v: int) -> int:
        """Validate that the memo byte budget is in range [1 MiB, 1 GiB]."""
        if not (1024 * 1024 <= v <= 1024 * 1024 * 1024):
            raise ValueError(
                "Completion cache max bytes must be between 1 MiB and 1 GiB inclusive."
            )
        return v

    @field_validator("cors_allow_origins")
    @classmethod
    def reject_wildcard_origin(cls, v: list[str]) -> list[str]:
        """Refuse `*`, which does not mean what an operator setting it expects.

        Starlette does not send `Access-Control-Allow-Origin: *` when credentials
        are enabled -- it **reflects the caller's own Origin** and sets
        `Access-Control-Allow-Credentials: true`. So `*` is not a permissive-but-
        anonymous setting; it is "every origin, individually, with credentials",
        which is the exact defect ROADMAP 2.3 exists to remove. Failing at boot with
        this message beats a service that reads as configured and answers everyone.

        Mirrored by `scheduler.core.config.Settings.reject_wildcard_origin`.
        """
        if any(origin.strip() == "*" for origin in v):
            msg = (
                "cors_allow_origins must not contain '*': with credentials enabled "
                "Starlette does not send a wildcard, it reflects the caller's Origin "
                "back, allowing every origin individually. List the origins instead."
            )
            raise ValueError(msg)
        return v

    @field_validator(
        "zenoh_peer_endpoints", "bootstrap_routers", "cors_allow_origins", mode="before"
    )
    @classmethod
    def parse_zenoh_peer_endpoints(cls, v: Any) -> list[str]:
        """Parse list of peer endpoints/bootstrap routers from string, JSON, or list.

        Raises ValueError if any endpoint is empty or whitespace-only.
        """
        raw_items: list[Any] = []
        if isinstance(v, list):
            raw_items = v
        elif isinstance(v, str):
            val = v.strip()
            if not val:
                return []
            if val.startswith("[") and val.endswith("]"):
                # Bracketed means JSON. `[tcp/a:7447,tcp/b:7447]` used to become one
                # endpoint with the brackets in it (M-868c76fda4).
                try:
                    parsed = json.loads(val)
                except json.JSONDecodeError as exc:
                    msg = f"Bracketed value is not a JSON list: {exc}"
                    raise ValueError(msg) from exc
                raw_items = parsed if isinstance(parsed, list) else [val]
            else:
                raw_items = val.split(",")
        else:
            # As the Scheduler's twin (M-8923a73103): a JSON-decoded `7447`, `null` or
            # object used to become [] and empty the endpoint list without a word
            # (M-6a3eeacdaa).
            msg = f"Expected a list or a comma-separated string, got {type(v).__name__}."
            raise ValueError(msg)

        parsed_items: list[str] = []
        for item in raw_items:
            item_str = str(item).strip()
            if not item_str:
                raise ValueError("Peer endpoint cannot be empty or whitespace-only.")
            parsed_items.append(item_str)
        return parsed_items

    @classmethod
    def settings_customise_sources(
        cls,
        _settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Customise settings sources to allow lenient list parsing in env / dotenv.

        By default, pydantic-settings tries to parse list annotations as JSON.
        If JSON parsing fails, we fall back to raw string so that our before
        validator can parse comma-separated lists.
        """

        # Patch EnvSettingsSource
        if hasattr(env_settings, "decode_complex_value"):
            orig_env_decode = env_settings.decode_complex_value

            def custom_env_decode(field_name: str, field: Any, value: Any) -> Any:
                if field_name in (
                    "zenoh_peer_endpoints",
                    "bootstrap_routers",
                    "cors_allow_origins",
                ):
                    try:
                        return json.loads(value)
                    except (ValueError, TypeError, json.JSONDecodeError):
                        return value
                return orig_env_decode(field_name, field, value)

            env_settings.decode_complex_value = custom_env_decode  # type: ignore

        # Patch DotEnvSettingsSource
        if hasattr(dotenv_settings, "decode_complex_value"):
            orig_dotenv_decode = dotenv_settings.decode_complex_value

            def custom_dotenv_decode(field_name: str, field: Any, value: Any) -> Any:
                if field_name in (
                    "zenoh_peer_endpoints",
                    "bootstrap_routers",
                    "cors_allow_origins",
                ):
                    try:
                        return json.loads(value)
                    except (ValueError, TypeError, json.JSONDecodeError):
                        return value
                return orig_dotenv_decode(field_name, field, value)

            dotenv_settings.decode_complex_value = custom_dotenv_decode  # type: ignore

        return (
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )


@lru_cache
def get_settings() -> Settings:
    """Retrieve the cached global settings instance.

    Returns:
        Settings: The loaded Settings instance.
    """
    return Settings()
