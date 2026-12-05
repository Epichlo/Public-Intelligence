#!/usr/bin/env python3
"""A stand-in Ollama server for environments that have neither Ollama nor a GPU.

The Node treats Ollama as an external HTTP dependency: it lists models from
`/api/tags`, asks for context lengths from `/api/show`, and generates from
`/api/generate`. This script serves exactly those endpoints -- and nothing else --
with one deterministic model, so a topology without a model daemon (CI, or a
container stack) can still exercise everything between the gateway and the model.

It exists because the model daemon is out of scope for the topology under test,
NOT because any part of the stack under test is fake: the node, scheduler, mesh
transport, gateway and credential path it serves are all the real system.

Used by the `fake-ollama` profile in docker-compose.test.yml:

    docker compose -f docker-compose.test.yml --profile fake-ollama up
    # with NODE_OLLAMA_HOST=http://ollama-spoof:11434 on the workers

Stdlib only, so the image that ships it needs no pip install at all.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# The one model this server hosts. docker-compose.test.yml's end-to-end job
# requests it by name; the matchmaker filters nodes on advertised model names, so
# the name must match what the requester asks for.
MODEL_NAME = "ci-test-model"

# A digest is required for the node's context-length resolution path; it keys the
# cache in node/clients/ollama.py. Content never changes, so the digest never does.
MODEL_DIGEST = "sha256:" + hashlib.sha256(MODEL_NAME.encode("utf-8")).hexdigest()

# A prompt containing this is answered with the first half of the text and then an
# error line, which is what real Ollama sends when its runner dies mid-reply. It is
# in the prompt rather than a second model name so the catalogue stays one model.
# The error names a path so a test can show it never reaches a requester.
# See specs/stand-in-ollama-fails-midway.md.
FAIL_MIDWAY = "[spoof-ollama:fail-midway]"
FAIL_MIDWAY_ERROR = "llama runner process has terminated (simulated) /spoof/models/blob-7f3a"


def generated_text(model: str, prompt: str) -> str:
    """Deterministic completion body.

    Embeds a prompt digest so a green assertion proves the request travelled the
    whole path -- the gateway's prompt is what comes back -- rather than merely
    that SOME 200 arrived.
    """
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:12]
    return f"[spoof-ollama:{model}:{digest}] echo of {len(prompt)} chars"


class Handler(BaseHTTPRequestHandler):
    """The three Ollama endpoints the Node reads, and nothing else."""

    server_version = "spoof-ollama/1.0"

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self) -> None:
        if self.path == "/":
            self._send_json({"status": "ok", "spoof": True})
        elif self.path == "/api/tags":
            self._send_json(
                {
                    "models": [
                        {
                            "name": MODEL_NAME,
                            "model": MODEL_NAME,
                            "size": 2048,
                            "digest": MODEL_DIGEST,
                            "details": {"family": "spoof", "parameter_size": "0B"},
                        }
                    ]
                }
            )
        else:
            self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:
        if self.path == "/api/show":
            # Empty model_info sends the node down its documented fallback (2048);
            # the real endpoint is only consulted to resolve a context length.
            self._send_json({"model_info": {}})
        elif self.path == "/api/generate":
            body = self._read_json()
            model = str(body.get("model") or MODEL_NAME)
            if model != MODEL_NAME:
                # Real Ollama 404s a model it does not host. Echoing any name back let
                # the node's not-found path go untested end to end (M-a7f5575bc3).
                self._send_json({"error": f"model '{model}' not found"}, status=404)
                return
            prompt = str(body.get("prompt") or "")
            text = generated_text(model, prompt)
            # Echo the generation cap it was sent, so a test can see that the
            # gateway's `max_tokens` arrived here as `options.num_predict`.
            options = body.get("options")
            cap = options.get("num_predict") if isinstance(options, dict) else None
            if isinstance(cap, int) and not isinstance(cap, bool):
                text = f"{text} [num_predict={cap}]"
            # Likewise the gateway's `temperature`, as `options.temperature`.
            temperature = options.get("temperature") if isinstance(options, dict) else None
            if isinstance(temperature, (int, float)) and not isinstance(temperature, bool):
                text = f"{text} [temperature={float(temperature)}]"
            fail_midway = FAIL_MIDWAY in prompt
            # Real /api/generate streams unless told `"stream": false`; reading an
            # omitted field as false served one body where NDJSON was due (M-710a0cd190).
            if body.get("stream", True):
                # NDJSON lines -- the framing node/clients/ollama.py iterates. No
                # chunked encoding: the handler speaks HTTP/1.0 by default, where
                # the connection close is what ends the body.
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                halves = (text[: len(text) // 2], text[len(text) // 2 :])
                for chunk in halves[:1] if fail_midway else halves:
                    line = json.dumps({"model": model, "response": chunk, "done": False}).encode(
                        "utf-8"
                    )
                    self.wfile.write(line + b"\n")
                    self.wfile.flush()
                if fail_midway:
                    # No `done` line: real Ollama ends a broken stream on the error.
                    self.wfile.write(json.dumps({"error": FAIL_MIDWAY_ERROR}).encode() + b"\n")
                    self.wfile.flush()
                    return
                final = json.dumps({"model": model, "response": "", "done": True})
                self.wfile.write(final.encode("utf-8") + b"\n")
                self.wfile.flush()
            elif fail_midway:
                self._send_json({"error": FAIL_MIDWAY_ERROR}, status=500)
            else:
                self._send_json({"model": model, "response": text, "done": True})
        else:
            self._send_json({"error": "not found"}, status=404)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        print(f"[spoof-ollama] {self.address_string()} {format % args}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=11434)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[spoof-ollama] serving model {MODEL_NAME!r} on {args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
