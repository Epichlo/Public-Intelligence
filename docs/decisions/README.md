# Decisions

One file per question from **Stage D** of `ROADMAP.md`. Stage D exists because the
code had been assuming answers to questions nobody had written down, and each wrong
assumption was cheap to correct on paper and expensive to correct after another
month of building.

Each record states the decision, the reasoning, **what it costs**, and — the part
that makes these more than prose — **what in the code changes because of it**. A
decision with no consequence in the tree is a decision that was not really made.

| # | Question | Decision | Record |
|---|----------|----------|--------|
| D1 | How does a requester know a node ran the model? | Invite-only trusted hosts, plus sampled canary verification | [D1](D1-execution-integrity.md) |
| D2 | Do the economics close? | **No.** v1 is a donation network with non-redeemable credits | [D2](D2-economics.md) |
| D3 | ToS, acceptable use, operator liability | Written, self-hosted-scoped, **not reviewed by counsel** | [D3](D3-terms-and-liability.md) |
| D4 | Sybil resistance | Invite codes at registration | [D4](D4-sybil-resistance.md) |
| D5 | "Decentralised" versus one instance | Narrow the claim to "community-hosted, single coordinator" -- the coordinator is the one you run yourself, consistent with D6 | [D5](D5-decentralisation-claim.md) |
| D6 | Is there a network, and who runs it? | **No network.** Ship a self-hosted product; installer defaults to localhost | [D6](D6-is-there-a-network.md) |
| D7 | A second pair of eyes | **Unresolved and unresolvable from inside.** Substitute recorded | [D7](D7-second-pair-of-eyes.md) |
| D8 | The wedge | Self-hosted OpenAI-compatible control plane for hardware you already own | [D8](D8-the-wedge.md) |
| D10 | Who may remove a node? | The node itself, or the operator with a separate operator token | [D10](D10-eviction-needs-identity.md) |
| D11 | Who may read the dashboard? | The operator: dashboard reads need `X-Operator-Token`; unset refuses | [D11](D11-dashboard-reads-need-the-operator.md) |
| D12 | May a node reach its Scheduler over plain HTTP? | Only on the local network; otherwise HTTPS, refused at config validation | [D12](D12-https-off-the-local-network.md) |
| D13 | Does the Scheduler believe whatever answers a mesh query? | No: nodes sign every reply; unsigned or invalid is a 502 | [D13](D13-signed-mesh-replies.md) |
| D14 | What does the Stop hook defend against? | Honest or lazy sessions, stale bundles, accidental env differences -- not an agent that edits `.git/`, the hooks or settings | [D14](D14-what-the-stop-hook-defends.md) |
| D15 | May a host read its own usage? | Yes, its own only: the fleet token plus its `X-Node-Credential`, relayed by the node's control API | [D15](D15-a-host-reads-its-own-contribution.md) |
| D16 | What does the gateway answer for a model no node serves? | 404 `model_not_found` when nodes are registered and none lists it; 503 when it is listed but unservable, or the fleet is empty | [D16](D16-unknown-model-is-404.md) |
| D17 | Where does the playground's credential come from? | The dashboard's server asks the Scheduler for a one-hour `playground` token with the operator token, in memory only | [D17](D17-the-playgrounds-credential.md) |
| D18 | How does the dashboard know a request is local? | From the socket, never the headers: it binds 127.0.0.1, serves credentials only on a loopback bind, and remote mode disables them | [D18](D18-the-dashboard-trusts-its-socket-not-its-headers.md) |
| D19 | May the Scheduler dial a node over plain HTTP? | Only on the local network (D12's rule, one shared copy); otherwise refused, and the node is reached over the mesh. Numbered D15 until 2026-11-24 | [D19](D19-no-plaintext-dial-off-the-lan.md) |
| D20 | Who may call the Scheduler's `POST /infer`? | A requester with a JWT, as for `/v1/chat/completions`; and since it duplicated the gateway, it is removed: 410 Gone with a pointer. The fleet token alone is 401 | [D20](D20-infer-needs-a-requester.md) |
| D21 | Does local traffic honour HTTP_PROXY? | Never: a `host_is_local` destination is dialled directly (httpx `trust_env=False`, urllib `LocalDirectProxyHandler`, curl `--noproxy`); remote URLs still honour it | [D21](D21-local-traffic-is-never-proxied.md) |
| D22 | Whose answers may the node's completion memo share? | Only one requester's: the Scheduler sends a per-node HMAC pseudonym of the tenant as `cache_scope`, the memo keys on it, and an unscoped request is never memoised | [D22](D22-the-memo-is-per-tenant.md) |
| D23 | What may a test assume about the platform it runs on? | Nothing it does not check: bash by resolved path, no reverse-DNS in stand-in servers, no IPv6; fake programs portable to Windows; real defects fixed in code (fingerprint autocrlf and tree-kill on Windows, ledger paths, IPv4-only mesh); five POSIX-only tests skip on Windows, each listed; the gate type-checks every tree as win32 too | [D23](D23-what-a-test-may-assume-about-its-platform.md) |
| D24 | What counts as crossing a NAT? | A kernel NAT built from network namespaces, for the mechanism: real processes, the boundary measured first, and a negative control that must fail. The gate runs it as root, or in CI through `sudo -n`; elsewhere it is UNVERIFIED. An ISP's NAT is still unearned | [D24](D24-what-counts-as-crossing-a-nat.md) |
| D25 | What does a browser check of the dashboard prove? | That a person sees what the real processes did: the poll, the playground, Contributed's refresh, start/stop agreeing with the node, no secret in any response, and remote mode refusing (and saying so). The browser half observes; Python judges. Playwright's Chromium or the system's Chrome; neither is UNVERIFIED | [D25](D25-what-a-browser-check-proves.md) |
| D27 | Does install.ps1 wait for registration, or fail when it does not happen? | Neither: it matches install.sh, reading the node's `/health/ready` once (3 s, no proxy, a 503 body read) and printing the same `Registration:` line; the exit code never changes. CI's Windows install job has no Scheduler | [D27](D27-the-windows-installer-reports-it-does-not-gate.md) |

## How to read these

They are dated and they are revisable. A decision record is not a promise that the
answer is right; it is a record that the question was asked, answered deliberately,
and that the answer is now load-bearing somewhere. When one turns out to be wrong,
edit it in place with a `## Revised` section rather than quietly deleting it — the
wrong answer is the useful part of the history.

D7 is the one that stays open. It is the only question here that cannot be answered
by the party asking it.
