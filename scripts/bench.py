#!/usr/bin/env python3
"""Measure time to first token and decode rate through the gateway, and without it.

    PI_API_KEY=... .venv/bin/python scripts/bench.py \\
        --gateway http://127.0.0.1:8000 --ollama http://127.0.0.1:11434 \\
        --model llama3.2:1b --model qwen2.5:0.5b --runs 5 --out bench.json

For each model it sends the same streamed chat completion `--runs` times to two
places: the Scheduler's OpenAI-compatible gateway (which dispatches to a node, which
proxies to Ollama) and Ollama's own OpenAI-compatible endpoint directly. The
difference between the two is what Public Intelligence adds to a request. One
unmeasured warm-up request per target and model goes first, so a model load is
never timed.

Time to first token (TTFT) is measured from sending the request to the first content
delta. The decode rate is the tokens after the first divided by the time after it,
counting one streamed content delta as one token, which is how Ollama streams. The
requester key comes from `PI_API_KEY`, never argv, so it stays out of process
listings.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROMPT = "List five uses of a hash map, one short line each."
MAX_TOKENS = 128


@dataclass(frozen=True)
class Sample:
    """One streamed completion: seconds to the first token, seconds in all, tokens."""

    ttft_s: float
    total_s: float
    tokens: int


def delta_text(line: str) -> str | None:
    """The content a server-sent-events line carries, or None if it carries none."""
    if not line.startswith("data:"):
        return None
    data = line[len("data:") :].strip()
    if data == "[DONE]":
        return None
    choices = json.loads(data).get("choices") or []
    if not choices:
        return None
    content = choices[0].get("delta", {}).get("content")
    return content if isinstance(content, str) and content else None


def summarise(samples: list[Sample]) -> dict[str, Any]:
    """Median and p90 TTFT in ms, median decode rate in tokens/s. Refuses bad samples."""
    if not samples:
        raise ValueError("no samples: nothing was measured")
    for sample in samples:
        if sample.tokens < 2 or sample.total_s <= sample.ttft_s:
            raise ValueError(f"a reply of fewer than 2 tokens has no decode rate: {sample}")
    ttfts = sorted(s.ttft_s * 1000 for s in samples)
    rates = [(s.tokens - 1) / (s.total_s - s.ttft_s) for s in samples]
    p90_index = min(len(ttfts) - 1, round(0.9 * (len(ttfts) - 1)))
    return {
        "runs": len(samples),
        "ttft_ms_median": statistics.median(ttfts),
        "ttft_ms_p90": ttfts[p90_index],
        "decode_tok_s_median": statistics.median(rates),
        "tokens_median": statistics.median(s.tokens for s in samples),
    }


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def measure(url: str, key: str, model: str, run: int) -> Sample:
    """Send one streamed chat completion to `url` and time it.

    The prompt opens with the run's number, so no two runs share a prefix and
    Ollama's prompt cache cannot answer the prompt for free: TTFT includes the
    prompt's evaluation, as it would for a new conversation.
    """
    body = {
        "model": model,
        "stream": True,
        "max_tokens": MAX_TOKENS,
        "temperature": 0,
        "messages": [{"role": "user", "content": f"Request {run}. {PROMPT}"}],
    }
    request = urllib.request.Request(
        f"{url}/v1/chat/completions",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    started = time.perf_counter()
    first: float | None = None
    tokens = 0
    with _OPENER.open(request, timeout=300) as response:
        for raw in response:
            if delta_text(raw.decode("utf-8").strip()) is None:
                continue
            tokens += 1
            if first is None:
                first = time.perf_counter() - started
    total = time.perf_counter() - started
    return Sample(ttft_s=first if first is not None else total, total_s=total, tokens=tokens)


def hardware() -> dict[str, Any]:
    """What the numbers were measured on: they mean nothing without it."""
    cpu = platform.processor() or platform.machine()
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    memory_gb = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal"):
                memory_gb = round(int(line.split()[1]) / 1024 / 1024, 1)
    except OSError:
        pass
    return {
        "cpu": cpu,
        "logical_cpus": os.cpu_count(),
        "memory_gb": memory_gb,
        "gpu": None,
        "os": platform.platform(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--gateway", required=True, help="the Scheduler's base URL")
    parser.add_argument("--ollama", required=True, help="Ollama's base URL, for the baseline")
    parser.add_argument("--model", action="append", required=True)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    key = os.environ.get("PI_API_KEY", "")
    if not key:
        parser.error("PI_API_KEY must hold a requester key for the gateway")

    results: list[dict[str, Any]] = []
    for model in args.model:
        for target, url, target_key in (
            ("direct Ollama", args.ollama, "ollama"),
            ("through the gateway", args.gateway, key),
        ):
            measure(url, target_key, model, 0)  # warm-up, not timed
            samples = [
                measure(url, target_key, model, run + 1000 * len(results))
                for run in range(1, args.runs + 1)
            ]
            summary = summarise(samples)
            results.append({"model": model, "path": target, **summary})
            print(
                f"{model:<14} {target:<20} TTFT {summary['ttft_ms_median']:7.0f} ms "
                f"(p90 {summary['ttft_ms_p90']:.0f})  decode "
                f"{summary['decode_tok_s_median']:5.1f} tok/s",
                flush=True,
            )

    report = {
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "prompt": PROMPT,
        "max_tokens": MAX_TOKENS,
        "runs_per_cell": args.runs,
        "hardware": hardware(),
        "results": results,
    }
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
