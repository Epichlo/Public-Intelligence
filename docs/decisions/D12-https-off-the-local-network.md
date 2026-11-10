# D12 — May a node talk to its Scheduler over plain HTTP?

*2026-11-10. Delegated by the owner; found by the repository audit (finding
M-70bfa11d56).*

## Question

`NODE_SCHEDULER_URL` accepted `http://` for any host. The node sends its own
credential (`X-Node-Credential`) and the fleet token (`X-Network-Auth-Token`) on every
request to that URL. Over plain HTTP to a remote host, anyone on the path reads both,
and with them can call this node's control API and forge its mesh envelopes.

## Decision

The node refuses, at configuration validation, a plain `http://` Scheduler URL whose
host is not local. "Local" means: `localhost`; a loopback, RFC1918, IPv6 ULA or
link-local address; a single-label name (docker-compose service names, LAN hostnames);
or a `.local` (mDNS) name. Everything else must be `https://`. There is no opt-out
flag, because a flag that turns the check off is the default someone copies.

## What it costs

- **A remote deployment needs TLS.** An operator running the Scheduler on a public
  host must put a certificate in front of it before nodes will start. A reverse proxy
  is enough; the Scheduler itself does not terminate TLS.
- **Name-based trust is a heuristic.** A single-label or `.local` name is assumed
  local because it resolves through the LAN or a search domain; a search domain that
  points at a public host would be let through. Addresses are judged exactly.
- **A numeric host is an address, never a name.** The first cut treated any dot-less
  host as a single-label name, so `http://134744072` and `http://0x08080808` passed —
  and getaddrinfo resolves both to 8.8.8.8 (independent verifier, 2026-11-10). Any
  host `socket.inet_aton` parses (decimal, octal, hex, short forms like `10.1`) is now
  judged as the address it parses to, so `0x7f000001` stays loopback and the public
  spellings are refused. A numeric-looking host `inet_aton` rejects (`4294967296`,
  `0x`) is refused outright rather than handed to the single-label rule. This is the
  only copy of the check; the Scheduler has none.
- **A non-ASCII host is refused for plain http://.** getaddrinfo IDNA-encodes a
  host before resolving it, which folds fullwidth digits to ASCII and reads U+3002 as
  a dot, so a dot-less run of fullwidth digits spelling `134744072` is 8.8.8.8 while
  looking like a single label (independent verifier, third pass, 2026-11-10).
  Refusing every non-ASCII host is narrower to reason about than re-implementing
  IDNA here; an IDN LAN name can be written in its punycode form.
- **CGNAT / Tailscale (`100.64.0.0/10`) is not local.** Those links usually encrypt
  already, but this check cannot know that; such deployments use a MagicDNS
  single-label name or HTTPS.
- **The refusal is at start-up, not install.** `install.sh` writes whatever URL it is
  given; the node then refuses to start with the error naming this decision.
- **Ollama is out of scope.** `NODE_OLLAMA_HOST` receives prompts but no credential.

## What changes in the code

- `node.core.configuration.require_https_unless_local`, applied to `scheduler_url`
  by a field validator after the existing scheme check.
- `packages/node/tests/test_scheduler_url_needs_https.py`: both sides of the rule
  (10 refused URLs were red before the change, all 30 cases pass after; the numeric
  bypass cases added 7 more red-then-green, 42 cases in all).
- `tests/test_shipped_scheduler_urls_validate.py` reads the defaults out of
  `docker-compose*.yml`, `install.sh` and `install.ps1` and validates each.
- `docs/OPERATING.md` states the rule.
