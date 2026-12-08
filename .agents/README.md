# Agent transcripts (July-August 2026) -- DO NOT READ THESE AS A DESCRIPTION OF THE SYSTEM

Everything in this directory is a working note from an earlier multi-agent run: briefs,
analyses, handoffs and self-reviews. They record what those agents planned, believed
or claimed at the time. Many of the claims were false then, and many more are stale
now. Kept for the reasoning and the history, not as documentation.
`.remediation/exclusions.md` explains why the audit read them anyway.

What exists is described by `ROADMAP.md`, `STATUS.md` and the code.

Claims made here that are false as of 2026-11-15:

| Claim in these notes | Reality |
|---|---|
| Split inference works, and remote hosts get "zero prompt leakage" / "absolute privacy" because they see only activations | Split inference is not implemented (`CLAUDE.md`); its code is in `experimental/`, cut from v1. The privacy claim was never true: layer-0 activations are embedding rows and can be inverted to token ids. |
| CORS `allow_origins=["*"]` with `allow_credentials=True` | Removed 2026-08-06. Both services refuse `*` in `cors_allow_origins`. |
| `TELEMETRY_SECRET_KEY` with a published default, written by the installer | Removed (ROADMAP 2.7). Mesh envelopes are keyed on each node's own credential. |
| The gateway falls back to a built-in RSA public key | Removed (ROADMAP C4). With no key configured it refuses every token. |
| The website proxies (`/api/node/control`, `/api/sandbox/logs/stream`, ...) need no auth | `packages/website/src/middleware.ts` admits loopback callers only, and the node's control routes require its token. |
| "No caveats", "verified", "production-ready" | Self-assessments by the agent that wrote the code. See `.claude/rules/verification.md`. |
