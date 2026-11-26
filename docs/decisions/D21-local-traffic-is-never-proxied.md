# D21 — Does local traffic honour HTTP_PROXY?

*2026-11-26. Decided during the v1 completion work. Numbered D21 because D19 and D20
are taken on the audit branch.*

## Question

httpx (and so the `ollama` client, which wraps it) and urllib both read
`HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` from the environment, and neither
bypasses `127.0.0.1` unless `NO_PROXY` says so. On a host behind a corporate proxy
the node's call to its own Ollama, and the Scheduler's call to a node on the LAN,
went to the proxy. Two failures at once: the calls broke (the proxy cannot reach
the operator's loopback), and the prompt was handed to whoever runs the proxy.

## Decision

**A destination for which `pi_shared.locality.host_is_local` is true is dialled
directly, never through a proxy from the environment. Anything else still honours
the environment**, so a remote https Scheduler behind a corporate proxy works.

- One predicate, in `pi_shared.locality`: the same one D12 uses to decide where
  plain http:// may carry a credential. The node's `_host_is_local` is now an alias
  of it. It lives in `pi_shared` because the two services disagreeing about it is
  silent: one side proxies a prompt the other side was promised stays on the LAN.
- httpx: every client is built with `trust_env=pi_shared.locality.trust_env_for(url)`,
  which is False for a local URL. Chosen over a shared transport with per-host
  proxy mounts because httpx mount patterns cannot express "single-label name",
  "RFC1918" or ".local"; the predicate can. Sites: `node.clients.ollama`,
  `node.clients.scheduler`, `scheduler.core.node_dispatch` (both paths).
- urllib: `pi_shared.locality.LocalDirectProxyHandler`, a `ProxyHandler` that
  declines local URLs, in the openers of `scripts/watch_scheduler.py` and
  `scripts/verify_walkthrough.py`.
- curl: `--noproxy "*"` on the loopback health probes in
  `scripts/launch_host_node.sh` and `scripts/verify_install.sh`.

## Consequences

- `trust_env=False` also stops httpx reading `SSL_CERT_FILE` / `SSL_CERT_DIR` and
  `.netrc` for that client. For a local https destination signed by a private CA,
  that CA must be in the system store. Accepted: no local https target exists in v1.
- Left alone, on purpose: `scripts/generate_status.py` and `scripts/bootstrap.sh`
  only ever dial GitHub, which is remote and should honour the proxy. The website's
  server-side `fetch` (undici) ignores `HTTP_PROXY` unless `NODE_USE_ENV_PROXY` is
  set, so it already dials the Scheduler directly.
- Enforced by `tests/test_loopback_never_proxied.py`: a recording stand-in proxy
  set in every proxy variable must see no connection from any loopback call, and
  must see the `CONNECT` of a remote https Scheduler call (the control that keeps
  the first assertion from being vacuous).
