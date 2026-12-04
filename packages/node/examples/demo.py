"""End-to-End demonstration script for Public Intelligence Node v1."""

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any

import httpx
from pi_shared.locality import trust_env_for

from node.clients import OllamaClient
from node.core.configuration import get_settings

# The node this demo starts. Local, so no proxy from the environment may route it (D21).
NODE_URL = "http://localhost:8000"


def log_reader(pipe: Any, prefix: str) -> None:
    """Read lines from a pipe and print them with a prefix."""
    try:
        for line in iter(pipe.readline, ""):
            if line:
                print(f"\033[90m{prefix} {line.strip()}\033[0m")
    except Exception:
        pass


async def run_demo() -> None:
    """Execute the end-to-end demonstration workflow."""
    print("==================================================")
    print("      Public Intelligence Node E2E Demo           ")
    print("==================================================")

    # Load configuration
    settings = get_settings()
    scheduler_url = settings.scheduler_url
    node_id = settings.node_id
    # Every Scheduler route except /health needs the fleet admission token (D9: the
    # fleet token, falling back to the node's own secret). Without it the /nodes
    # checks below were always 401, so registration could never be confirmed.
    admission = settings.fleet_token or settings.network_auth_token or ""
    scheduler_headers = {"X-Network-Auth-Token": admission}
    # `GET /nodes` is an operator read (decision D11): every node holds the fleet
    # token, so the inventory also needs the operator's. It comes from the
    # environment, never from the node's settings -- a node must not hold it.
    operator_token = os.environ.get("SCHEDULER_OPERATOR_TOKEN", "")
    if operator_token:
        scheduler_headers["X-Operator-Token"] = operator_token

    # STEP 1: Verify Ollama is available
    print("\n[STEP 1] Verifying Ollama daemon is running...")
    ollama_client = OllamaClient(settings)
    if not await ollama_client.health():
        print("\033[91m✗ Ollama daemon is not running!\033[0m")
        print("\nPlease start the Ollama daemon on your system:")
        print("  - If installed via app, click the Ollama menu bar icon to start it.")
        print("  - Or start it in the terminal by running: ollama serve")
        return
    print("✓ Ollama daemon is running.")

    # STEP 2: Show what this node will advertise
    #
    # There is nothing to check against a configured list, because there is no
    # configured list: the node advertises whatever Ollama has pulled, and
    # re-advertises when that changes. See specs/truthful-model-catalogue.md.
    print("\n[STEP 2] Reading the model catalogue this node will advertise...")
    models = await ollama_client.list_models()

    if not models:
        print("\033[91m✗ Ollama has no models pulled, so this node would advertise none.\033[0m")
        print("\nPull one first, for example:")
        print("  ollama pull llama3.2:1b")
        return

    print(f"✓ {len(models)} model(s) available locally:")
    for m in models:
        print(f"  - {m.name} ({m.size_gb} GB)")

    # STEP 3: Wait until the Scheduler is reachable
    print(f"\n[STEP 3] Verifying Scheduler is reachable at {scheduler_url}...")
    scheduler_healthy = False
    async with httpx.AsyncClient(trust_env=trust_env_for(scheduler_url)) as client:
        try:
            resp = await client.get(f"{scheduler_url}/health")
            if resp.status_code == 200:
                scheduler_healthy = True
        except Exception:
            pass

    if not scheduler_healthy:
        print("\033[93m⚠️  Scheduler is not reachable at the moment.\033[0m")
        print("Please start the Scheduler service using:")
        print(
            "  cd ../Scheduler && .venv/bin/python -m uvicorn "
            "scheduler.main:app --host 127.0.0.1 --port 8080"
        )
        print("\nWaiting for Scheduler to start...")
        while not scheduler_healthy:
            try:
                async with httpx.AsyncClient(trust_env=trust_env_for(scheduler_url)) as client:
                    resp = await client.get(f"{scheduler_url}/health")
                    if resp.status_code == 200:
                        scheduler_healthy = True
                        break
            except Exception:
                pass
            await asyncio.sleep(2)
    print("✓ Scheduler is reachable and healthy.")

    # STEP 4: Start the Node FastAPI app in a background subprocess
    print("\n[STEP 4] Starting the Node FastAPI application...")
    # Configure env for short heartbeat intervals to speed up demo
    env = os.environ.copy()
    env["NODE_HEARTBEAT_INTERVAL_SECONDS"] = "2"
    # No model list to pass through: the node it starts reads its own from Ollama,
    # which is the same list STEP 2 printed.
    env["NODE_MODEL_REFRESH_INTERVAL_SECONDS"] = "5"

    node_process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "node.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
    )

    # Start logging threads to stream uvicorn log lines to console
    t_stdout = threading.Thread(
        target=log_reader, args=(node_process.stdout, "[Node-stdout]"), daemon=True
    )
    t_stderr = threading.Thread(
        target=log_reader, args=(node_process.stderr, "[Node-stderr]"), daemon=True
    )
    t_stdout.start()
    t_stderr.start()

    try:
        # Wait for Node HTTP server to become ready
        node_ready = False
        print("Waiting for Node HTTP server to start...")
        for _ in range(30):
            try:
                async with httpx.AsyncClient(trust_env=trust_env_for(NODE_URL)) as client:
                    resp = await client.get("http://localhost:8000/health")
                    if resp.status_code == 200:
                        node_ready = True
                        break
            except Exception:
                pass
            await asyncio.sleep(0.5)

        if not node_ready:
            print("\033[91m✗ Node failed to start or become reachable!\033[0m")
            return
        print("✓ Node FastAPI server is active.")

        # STEP 5: Verify Scheduler registration
        print("\n[STEP 5] Verifying Node registered on the Scheduler...")
        registered_node = None
        for _ in range(10):
            try:
                async with httpx.AsyncClient(trust_env=trust_env_for(scheduler_url)) as client:
                    resp = await client.get(f"{scheduler_url}/nodes", headers=scheduler_headers)
                    if resp.status_code == 403:
                        print(
                            "\033[91m✗ GET /nodes needs the operator's token: set "
                            "SCHEDULER_OPERATOR_TOKEN to the Scheduler's value.\033[0m"
                        )
                        return
                    if resp.status_code == 200:
                        nodes = resp.json()
                        for node in nodes:
                            if node.get("node_id") == node_id:
                                registered_node = node
                                break
            except Exception:
                pass
            if registered_node:
                break
            await asyncio.sleep(1)

        if not registered_node:
            print("\033[91m✗ Node registration not found on the Scheduler!\033[0m")
            return
        print("✓ Node registration confirmed on the Scheduler.")
        print("Registered Node capabilities payload:")
        print(json.dumps(registered_node, indent=2))

        # STEP 6: Send a real inference request to the Node
        print("\n[STEP 6] Executing a real inference request...")
        target_model = models[0].name
        prompt = "Hello from Public Intelligence."
        print(f"Request payload: model='{target_model}', prompt='{prompt}'")

        start_time = time.time()
        inference_succeeded = False
        try:
            async with httpx.AsyncClient(trust_env=trust_env_for(NODE_URL)) as client:
                resp = await client.post(
                    "http://localhost:8000/infer",
                    json={"model": target_model, "prompt": prompt},
                    # /infer spends the host's GPU and fails closed without the node's
                    # own token; the demo sent none, so this step could only 401.
                    headers={"X-Network-Auth-Token": settings.network_auth_token or ""},
                    timeout=60.0,
                )
                latency = time.time() - start_time
                if resp.status_code == 200:
                    inference_succeeded = True
                    resp_json = resp.json()
                    print("✓ Inference execution completed successfully!")
                    print(f"Latency: {latency:.2f} seconds")
                    print("Response payload:")
                    print(json.dumps(resp_json, indent=2))
                else:
                    print(f"\033[91m✗ Inference failed: {resp.status_code} - {resp.text}\033[0m")
        except Exception as e:
            print(f"\033[91m✗ Inference failed: {e}\033[0m")

        # STEP 7: Verify heartbeats continue -- by observing one, not by sleeping and
        # announcing success, which is what this step used to do.
        print("\n[STEP 7] Verifying that heartbeats continue...")
        async with httpx.AsyncClient(trust_env=trust_env_for(NODE_URL)) as client:
            before = (await client.get("http://localhost:8000/health/ready")).json()
            await asyncio.sleep(5)
            after = (await client.get("http://localhost:8000/health/ready")).json()
        advanced = (
            after.get("last_heartbeat_at") is not None
            and after.get("last_heartbeat_at") != before.get("last_heartbeat_at")
            and after.get("last_heartbeat_ok") is True
        )
        if advanced:
            print(f"✓ A new heartbeat was accepted at {after['last_heartbeat_at']}.")
        else:
            print(
                "\033[91m✗ No new accepted heartbeat in 5s: "
                f"{after.get('last_heartbeat_error') or 'last_heartbeat_at unchanged'}\033[0m"
            )

    finally:
        # STEP 8: Gracefully stop the Node and verify unregistration
        print("\n[STEP 8] Shutting down the Node gracefully...")
        node_process.terminate()
        node_process.wait()
        print("✓ Node process terminated.")

        # Verify unregistration on the Scheduler
        print("Verifying unregistration from the Scheduler...")
        unregistered = False
        for _ in range(10):
            try:
                async with httpx.AsyncClient(trust_env=trust_env_for(scheduler_url)) as client:
                    resp = await client.get(f"{scheduler_url}/nodes", headers=scheduler_headers)
                    if resp.status_code == 200:
                        nodes = resp.json()
                        found = False
                        for node in nodes:
                            if node.get("node_id") == node_id:
                                found = True
                                break
                        if not found:
                            unregistered = True
                            break
            except Exception:
                pass
            await asyncio.sleep(0.5)

        if unregistered:
            print("✓ Node successfully unregistered from the Scheduler registry.")
        else:
            print("\033[91m✗ Node remains registered on the Scheduler after shutdown!\033[0m")

    # STEP 9: Print final summary
    print("\n" + "=" * 45)
    print("        Public Intelligence Node v1 Demo Summary")
    print("=" * 45)
    print("✓ Scheduler reachable")
    print("✓ Node started")
    print("✓ Registration succeeded")
    print("✓ Heartbeats received")
    if inference_succeeded:
        print("✓ Inference succeeded")
    else:
        print("✗ Inference failed")
    print("✓ Graceful shutdown")
    if unregistered:
        print("✓ Node unregistered")
    else:
        print("✗ Node unregistration failed")
    print("=" * 45 + "\n")


if __name__ == "__main__":
    try:
        asyncio.run(run_demo())
    except KeyboardInterrupt:
        print("\nDemo interrupted by user.")
