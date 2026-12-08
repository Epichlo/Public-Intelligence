"""Node runtime lifecycle orchestration."""

import asyncio
import logging
import os
import random
import socket
from asyncio import sleep as async_sleep
from contextlib import suppress
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any

from node.clients import OllamaClient, SchedulerClient, SchedulerError, ZenohHeartbeatClient
from node.clients.mesh_inference_server import ZenohInferenceServer
from node.core.completion_cache import CompletionCache
from node.core.configuration import Settings
from node.core.hardware import detect_gpu, detect_host_metrics, detect_ram_total_gb
from node.core.telemetry import TelemetryEmitter
from node.models import Heartbeat, ModelInfo, NodeInfo
from node.models.gpu_info import cpu_only_gpu

logger = logging.getLogger(__name__)


class Runtime:
    """Manages the lifecycle, registration, and periodic updates of the Node."""

    def __init__(
        self,
        settings: Settings,
        scheduler_client: SchedulerClient | None = None,
        ollama_client: OllamaClient | None = None,
        zenoh_client: ZenohHeartbeatClient | None = None,
        completion_cache: CompletionCache | None = None,
    ) -> None:
        """Initialize the Runtime.

        Args:
            settings: Loaded configuration settings.
            scheduler_client: Optional pre-configured Scheduler client.
            ollama_client: Optional pre-configured Ollama client.
            zenoh_client: Optional pre-configured Zenoh heartbeat client.
            completion_cache: Optional shared /infer completion memo. The same
                instance the API route serves from, so digest changes observed
                here invalidate what the route would otherwise serve stale.
        """
        self.settings = settings
        self.scheduler_client = scheduler_client or SchedulerClient(settings)
        self.ollama_client = ollama_client or OllamaClient(settings)
        self.zenoh_client = zenoh_client or ZenohHeartbeatClient(settings)
        self.completion_cache = completion_cache
        # Tag -> digest as last observed by the refresh loop. The tag is a
        # mutable name; this map is how a re-pull is told from name stasis.
        self._seen_model_digests: dict[str, str | None] = {}
        self.heartbeat_task: asyncio.Task[None] | None = None
        self.model_refresh_task: asyncio.Task[None] | None = None
        # Runs only while registration is outstanding, and exits as soon as it lands.
        # Re-armed if the Scheduler later forgets this node -- see `_heartbeat_loop`.
        self.registration_retry_task: asyncio.Task[None] | None = None
        # The payload to re-send on a retry. Held so a retry does not re-probe
        # hardware: the figures were measured at startup and do not change while
        # this process lives, and a retry loop that re-ran nvidia-smi every few
        # seconds during an outage would be its own problem.
        self.node_info: NodeInfo | None = None
        # What the Scheduler currently believes this node can serve. Compared against
        # a fresh Ollama read each refresh so the push happens only on real change --
        # the list is near-constant, and re-sending it every interval would put it on
        # the wire thousands of times a day to say nothing.
        self.advertised_models: list[ModelInfo] = []
        # Invariant: True means the Scheduler is believed to hold exactly
        # `advertised_models`. False means we do not know what it holds -- which is
        # the state after a 409, where the record was written by an earlier process.
        # A failed push leaves both fields untouched, so the retry falls out of the
        # ordinary difference check on the next refresh.
        #
        # This exists because a difference check alone is not sufficient at startup:
        # a node whose Ollama is now empty, whose Scheduler record still lists models
        # from a previous process, would compare [] against [] and never push.
        self.catalogue_synced = False
        self.telemetry_emitter: TelemetryEmitter | None = None
        # Serves inference over the Zenoh session rather than over an inbound HTTP port.
        # None until start() finds a live session; see specs/node-reachability.md.
        self.mesh_inference_server: ZenohInferenceServer | None = None
        self.is_running = False

        self.registration_status = "not_started"
        self.last_registration_error: str | None = None
        self.last_heartbeat_at: datetime | None = None
        self.last_heartbeat_ok = False
        self.last_heartbeat_error: str | None = None

    async def start(self) -> None:
        """Start the runtime by registering and starting background tasks."""
        if self.is_running:
            return
        self.is_running = True
        self.registration_status = "starting"

        try:
            # 1. Discover hosted models
            try:
                models = await self.ollama_client.list_models()
            except Exception as e:
                # %s, not a structlog-style `error=` kwarg: this is a stdlib Logger,
                # which raises TypeError on unknown kwargs -- so this handler used to
                # kill startup on the exact path meant to survive Ollama being down.
                logger.warning("Ollama model discovery failed, advertising none: %s", e)
                models = []
            # The first refresh compares against this; without it a re-pull before
            # that refresh went unnoticed (M-66610d4389).
            self._record_digests(models)

            # 2. Discover real hardware. `detect_gpu` already degrades internally;
            # this guard is for the case where it fails in a way it did not expect,
            # because advertising nothing is better than failing to register at all.
            try:
                gpu = await detect_gpu()
            except Exception as e:
                logger.warning("Hardware discovery failed, advertising cpu-only: %s", e)
                gpu = cpu_only_gpu()

            # 2.5. Build NodeInfo
            node_info = NodeInfo(
                node_id=self.settings.node_id,
                hostname=self.settings.hostname,
                region=self.settings.region,
                ip_address=self._resolve_ip(),
                cpu_cores=self._get_cpu_cores(),
                ram_total_gb=self._get_ram_total_gb(),
                gpu=gpu,
                available_models=models,
            )

            # 3. Register with Scheduler.
            #
            # A `SchedulerError` here is NOT fatal. It used to be: it propagated out
            # of `start()`, out of the FastAPI lifespan, and uvicorn reported
            # "Application startup failed. Exiting." A host booting while the
            # Scheduler was briefly down -- a Render cold start, a network blip --
            # was left with no node process at all. Everything after this point is
            # local or mesh-side and does not need the Scheduler to exist.
            #
            # Only SchedulerError is survivable. A ValidationError from NodeInfo or a
            # TypeError in a probe is a bug in this node, and starting degraded would
            # hide it. See specs/scheduler-outage-resilience.md.
            self.node_info = node_info
            if not self.is_running:
                # stop() ran while discovery was awaiting (M-387a444736).
                return
            try:
                await self._attempt_registration(node_info)
            except SchedulerError as e:
                # "Unreachable" only when nothing answered. A Scheduler that answered
                # 401 is reachable, and calling it unreachable sent hosts to check
                # their network when the fleet token was wrong.
                reason = (
                    "Scheduler unreachable"
                    if e.status_code is None
                    else f"Scheduler refused registration (HTTP {e.status_code})"
                )
                logger.warning("%s at startup, starting degraded and retrying: %s", reason, e)
                self.registration_status = "pending"
                self._arm_registration_retry()

            if not self.is_running:
                # stop() ran while registration was in flight. Its unregister may
                # have landed first, so unregister again rather than leave a node
                # the Scheduler believes is live, and start nothing.
                with suppress(Exception):
                    await self.scheduler_client.unregister(self.settings.node_id)
                return

            # 3.5. Start Zenoh heartbeat client
            self.zenoh_client.start()

            # 3.6. Start telemetry emitter
            if self.zenoh_client.session is not None:
                self.telemetry_emitter = TelemetryEmitter(
                    self.settings.node_id,
                    self.zenoh_client.session,
                    self.settings.network_auth_token,
                )
                self.telemetry_emitter.start()

                # 3.7. Serve inference over the mesh. This is what makes a node behind
                # NAT reachable: the Scheduler queries this session instead of dialling
                # an inbound port that does not exist.
                self.mesh_inference_server = ZenohInferenceServer(
                    self.settings, self.zenoh_client.session, self.ollama_client
                )
                self.mesh_inference_server.start()

            # 4. Start periodic heartbeats
            self.heartbeat_task = asyncio.create_task(self._heartbeat_loop())

            # 4.5. Start periodic model-catalogue refresh, so `ollama pull` and
            # `ollama rm` reach the Scheduler without restarting the node.
            self.model_refresh_task = asyncio.create_task(self._model_refresh_loop())
        except Exception:
            # Tear down whatever had started -- Zenoh session, telemetry, mesh
            # server, the registration itself. Only flipping is_running left them
            # up behind a node reporting itself stopped (M-1b1b090cee).
            if self.is_running:
                with suppress(Exception):
                    await self.stop()
            self.is_running = False
            self.registration_status = "failed"
            raise

    async def stop(self) -> None:
        """Stop the runtime, unregistering from Scheduler and cancelling tasks."""
        if not self.is_running:
            return
        self.is_running = False
        self.registration_status = "stopping"

        # Stop accepting mesh inference queries, then give any already being answered a
        # brief chance to reply rather than dropping a request the caller is waiting on.
        if self.mesh_inference_server is not None:
            with suppress(Exception):
                self.mesh_inference_server.stop()
            with suppress(Exception):
                await self.mesh_inference_server.wait_for_inflight(timeout=5.0)
            self.mesh_inference_server = None

        # The split-stage subscriber that used to be undeclared here is gone. It
        # was an UNAUTHENTICATED wildcard subscription on
        # `public-intelligence/net/tasks/*/tensors/*` which deserialised whatever
        # arrived and, for a `shm://` payload, read and unlinked host shared memory
        # by attacker-supplied name. ROADMAP 2.7 authenticated every mesh input that
        # changes registry state; this one changed none, so it sat outside that
        # scope. It served split inference, which is cut from v1 (ROADMAP N1/C2), so
        # there was nothing for an authenticated version of it to do.
        # Pinned by tests/test_no_unauthenticated_split_stage_listener.py.

        # Cancel background heartbeat task
        if self.heartbeat_task is not None:
            self.heartbeat_task.cancel()
            await self._reap(self.heartbeat_task)
            self.heartbeat_task = None

        # Cancel the registration retry task. Normally already finished -- it exits as
        # soon as registration lands -- but a node stopped during an outage is exactly
        # the case where it is still sleeping on a backoff.
        if self.registration_retry_task is not None:
            self.registration_retry_task.cancel()
            await self._reap(self.registration_retry_task)
            self.registration_retry_task = None

        # Cancel background model-catalogue refresh task
        if self.model_refresh_task is not None:
            self.model_refresh_task.cancel()
            await self._reap(self.model_refresh_task)
            self.model_refresh_task = None

        # Stop telemetry emitter
        if self.telemetry_emitter is not None:
            with suppress(Exception):
                await self.telemetry_emitter.stop()
            self.telemetry_emitter = None

        # Stop Zenoh heartbeat client
        with suppress(Exception):
            self.zenoh_client.stop()

        # Unregister from Scheduler (graceful, ignore errors)
        with suppress(Exception):
            await self.scheduler_client.unregister(self.settings.node_id)
        self.registration_status = "unregistered"

    async def _heartbeat_loop(self) -> None:
        """Periodic background loop that sends heartbeats to the Scheduler."""
        while self.is_running:
            # Nothing to heartbeat to yet. `/heartbeat` 404s for a node the registry
            # does not know, so posting while registration is outstanding would log an
            # error every interval and say nothing the retry loop is not already
            # handling. See specs/scheduler-outage-resilience.md.
            if self.registration_status != "registered":
                try:
                    await async_sleep(self.settings.heartbeat_interval_seconds)
                except asyncio.CancelledError:
                    break
                continue

            try:
                metrics = await self._collect_heartbeat_metrics()
                hb = Heartbeat(
                    node_id=self.settings.node_id,
                    timestamp=datetime.now(UTC),
                    queue_length=metrics["queue_length"],
                    cpu_utilization=metrics["cpu_utilization"],
                    ram_available_gb=metrics["ram_available_gb"],
                    gpu_utilization=metrics["gpu_utilization"],
                    vram_available_gb=metrics["vram_available_gb"],
                )
                await self.scheduler_client.heartbeat(hb)
                self.last_heartbeat_at = hb.timestamp
                self.last_heartbeat_ok = True
                self.last_heartbeat_error = None
                logger.info(
                    "Heartbeat sent successfully for node: %s",
                    self.settings.node_id,
                )

                try:
                    self.zenoh_client.publish(hb)
                    logger.info(
                        "Heartbeat published via Zenoh successfully for node: %s",
                        self.settings.node_id,
                    )
                except Exception as ze:
                    logger.error("Failed to publish heartbeat via Zenoh: %s", ze)
            except SchedulerError as e:
                self.last_heartbeat_ok = False
                self.last_heartbeat_error = str(e)

                # 404 means the Scheduler no longer has a record for this node -- it
                # restarted and lost its in-memory registry (ROADMAP 2.1), or evicted
                # this node as stale. Without this, the node heartbeats into a 404
                # every interval for the rest of its life and is never matchmade
                # again; the only recovery was a manual restart.
                if e.status_code == HTTPStatus.NOT_FOUND:
                    logger.warning("Scheduler has forgotten this node, re-registering: %s", e)
                    self.registration_status = "pending"
                    self._arm_registration_retry()
                else:
                    logger.error("Failed to send heartbeat: %s", e)
            except Exception as e:
                self.last_heartbeat_ok = False
                self.last_heartbeat_error = str(e)
                logger.error("Failed to send heartbeat: %s", e)

            try:
                await async_sleep(self.settings.heartbeat_interval_seconds)
            except asyncio.CancelledError:
                break

    async def _attempt_registration(self, node_info: NodeInfo) -> None:
        """Register once and reconcile the catalogue. Raises SchedulerError on failure.

        Shared by `start()` and the retry loop so a late registration leaves exactly
        the same state as an on-time one -- in particular so a node that registers
        after an outage still corrects a catalogue an earlier process left behind.
        """
        try:
            created = await self.scheduler_client.register(node_info)
        except SchedulerError as e:
            # Kept so /health/ready can say why the node is not registered. Before
            # this a refused node showed `scheduler_registered: false` and nothing
            # else, and the reason was only in the log.
            self.last_registration_error = str(e)
            raise
        self.last_registration_error = None
        self.registration_status = "registered"

        if created:
            # The registration payload carried the catalogue, so the Scheduler's
            # view and ours agree by construction.
            self.advertised_models = node_info.available_models
            self.catalogue_synced = True
        else:
            # A 409 means the Scheduler already had a record for this node_id,
            # written by an *earlier* process and carrying that process's model
            # catalogue. Registration cannot correct it -- it is a create, and the
            # 409 is swallowed -- and heartbeats carry no model list, so without
            # this push a node that restarts after an `ollama pull` stays
            # misadvertised for as long as the Scheduler lives. If the push fails,
            # `catalogue_synced` stays False and the refresh loop keeps retrying.
            await self._publish_model_catalogue(node_info.available_models)

    def _arm_registration_retry(self) -> None:
        """Start the retry loop, unless one is already running."""
        if self.registration_retry_task is not None and not self.registration_retry_task.done():
            return
        self.registration_retry_task = asyncio.create_task(self._registration_retry_loop())

    async def _registration_retry_loop(self) -> None:
        """Retry registration with exponential backoff until it succeeds.

        There is no attempt limit. A node whose Scheduler is down for a day should
        join when it comes back, not give up and require a manual restart -- the
        absence of any recovery path is the whole defect being fixed here.

        The delay is full jitter: `uniform(0, interval)` rather than `interval`. The
        situation that produces this is a Scheduler that was down and returned, which
        means every node in the fleet is retrying at the same moment; plain
        exponential backoff keeps them synchronised and lands the herd on a service
        that has only just started. (`random` here picks a sleep duration. It is not
        used for anything that needs to be unpredictable.)
        """
        interval = 1.0
        while self.is_running and self.registration_status != "registered":
            delay = random.uniform(0, min(interval, self.settings.registration_retry_max_seconds))
            try:
                await async_sleep(delay)
            except asyncio.CancelledError:
                break

            if not self.is_running or self.node_info is None:
                break

            try:
                await self._attempt_registration(self.node_info)
            except SchedulerError as e:
                interval = min(interval * 2, self.settings.registration_retry_max_seconds)
                logger.warning(
                    "Registration retry failed, next attempt in <=%.1fs: %s", interval, e
                )
                continue
            except asyncio.CancelledError:
                break
            except Exception:
                # Anything else ended this task silently: the exception sat on a task
                # nobody awaits and the node stayed "pending" for good (M-df6b896314).
                # Log it with its traceback and keep retrying on the same backoff.
                interval = min(interval * 2, self.settings.registration_retry_max_seconds)
                logger.exception(
                    "Registration retry raised unexpectedly, next attempt in <=%.1fs", interval
                )
                continue

            logger.info("Registered with Scheduler after retrying: %s", self.settings.node_id)
            return

    async def _model_refresh_loop(self) -> None:
        """Periodically re-read Ollama's model list and push it if it changed.

        Ollama has no change-notification API, so this polls. The interval is
        therefore the staleness bound: worst case, the Scheduler is wrong about this
        node's catalogue for `model_refresh_interval_seconds` after an `ollama pull`
        or `ollama rm`. See specs/truthful-model-catalogue.md.
        """
        while self.is_running:
            # Sleep first: the catalogue was read moments ago in `start()`, so an
            # immediate refresh would be a guaranteed no-op call to Ollama.
            try:
                await async_sleep(self.settings.model_refresh_interval_seconds)
            except asyncio.CancelledError:
                break
            if not self.is_running:
                break
            # `PUT /nodes/{id}/models` 404s for a node the Scheduler does not know.
            # Registration reconciles the catalogue itself when it lands, so there is
            # nothing for this loop to do until then.
            if self.registration_status != "registered":
                continue
            try:
                await self._refresh_model_catalogue()
            except Exception:
                # One failed refresh used to end this task silently, for good
                # (M-3c81c159b6). The next tick tries again.
                logger.exception("Model catalogue refresh failed; retrying next interval")

    async def _refresh_model_catalogue(self) -> None:
        """Read the current catalogue and push it to the Scheduler if it differs."""
        try:
            models = await self.ollama_client.list_models()
        except Exception as e:
            # Keep advertising the previous catalogue. "I cannot reach Ollama right
            # now" is not "I have no models": treating it as such would unadvertise
            # the whole node on a transient blip and re-advertise seconds later,
            # flapping the fleet catalogue and dropping the node out of matchmaking
            # for no reason. This is the opposite of the startup path, where
            # advertising nothing is correct because nothing has been advertised yet.
            logger.warning("Model refresh failed, keeping the advertised catalogue: %s", e)
            return

        # Digests are checked BEFORE the name-based early return below: a
        # re-pull changes no names, so the name diff alone never saw it, and
        # every previously-seen prompt kept serving the old weights' text
        # under the new model's name. A moved digest drops that tag's entries
        # from the completion memo; an unknown digest (Ollama reported none)
        # proves nothing and invalidates nothing.
        observed_digests: dict[str, str | None] = {model.name: model.digest for model in models}
        if self.completion_cache is not None:
            for name, digest in observed_digests.items():
                previous = self._seen_model_digests.get(name)
                if previous is not None and digest is not None and previous != digest:
                    dropped = self.completion_cache.invalidate_model(name)
                    if dropped:
                        logger.info(
                            "Model %s changed digest (%s -> %s); dropped %d memoized completion(s)",
                            name,
                            previous[:12],
                            digest[:12],
                            dropped,
                        )
        self._record_digests(models)

        # Names, not ModelInfo objects: names are all the Scheduler stores, so a
        # changed `size_gb` is not a change to anything it can act on. Sorted, because
        # a reordering of the same models is likewise not a change -- the matchmaker
        # does membership tests and `/v1/models` sorts.
        if self.catalogue_synced and self._model_names(models) == self._model_names(
            self.advertised_models
        ):
            return

        await self._publish_model_catalogue(models)

    def _record_digests(self, models: list[ModelInfo]) -> None:
        """Remember each tag's last KNOWN digest.

        Merged, not replaced: a refresh where Ollama reports no digest, or briefly
        omits a model, used to erase the previous one, so the re-pull after it
        compared against nothing and invalidated nothing (M-5ddd2c86b8).
        """
        for model in models:
            if model.digest is not None:
                self._seen_model_digests[model.name] = model.digest

    @staticmethod
    def _model_names(models: list[ModelInfo]) -> list[str]:
        """Return the comparable identity of a catalogue: its model names, sorted."""
        return sorted(m.name for m in models)

    async def _publish_model_catalogue(self, models: list[ModelInfo]) -> bool:
        """Send `models` to the Scheduler, recording them as advertised only if it lands.

        A failed push must not update `advertised_models` or set `catalogue_synced`.
        If it did, the node would believe the Scheduler agrees with it and would never
        retry -- leaving the fleet catalogue permanently wrong after one dropped
        request. Returns whether the push succeeded.
        """
        try:
            await self.scheduler_client.update_models(self.settings.node_id, models)
        except Exception as e:
            logger.warning("Failed to publish model catalogue, will retry: %s", e)
            return False

        self.advertised_models = models
        self.catalogue_synced = True
        logger.info(
            "Published model catalogue for node %s: %s",
            self.settings.node_id,
            self._model_names(models),
        )
        return True

    @staticmethod
    async def _reap(task: "asyncio.Task[Any]") -> None:
        """Await a cancelled task, whatever it ended with.

        A task that had already died with an error re-raised it here, and stop()
        skipped the rest of its shutdown (M-bffdf8488a). It is logged instead.
        """
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("A background task had failed before stop()")

    def _resolve_ip(self) -> str:
        """Resolve settings hostname to an IP address."""
        if self.settings.hostname == "localhost":
            return "127.0.0.1"
        try:
            return socket.gethostbyname(self.settings.hostname)
        except socket.gaierror as e:
            # Still 127.0.0.1, but said: it was silent (M-6ce0206e36).
            logger.warning(
                "Hostname %r does not resolve (%s); advertising 127.0.0.1",
                self.settings.hostname,
                e,
            )
            return "127.0.0.1"

    def _get_cpu_cores(self) -> int:
        """Determine CPU cores available on the system."""
        return os.cpu_count() or 4

    def _get_ram_total_gb(self) -> float:
        """Retrieve total system RAM in gigabytes, measured from the host."""
        return detect_ram_total_gb()

    async def _collect_heartbeat_metrics(self) -> dict[str, Any]:
        """Measure current utilisation for a heartbeat report.

        These are not cosmetic. The Scheduler filters on `vram_available_gb` and
        scores nodes on all five, so the constants this used to return meant a node
        was excluded from every VRAM-gated task and scored identically to every
        other node. See specs/real-heartbeat-metrics.md.

        `detect_host_metrics` degrades internally rather than raising, so a host that
        cannot read its own GPU keeps heartbeating instead of being evicted as stale.
        """
        metrics = await detect_host_metrics()
        return {
            # The node has no internal work queue: requests are served as they
            # arrive, by the HTTP route and the mesh server. This field stays in
            # the heartbeat wire contract -- the Scheduler scores on it -- but its
            # only producer was the deleted `task_queue` worker loop, which
            # nothing ever fed, so it reported 0 on every live node already.
            "queue_length": 0,
            "cpu_utilization": metrics.cpu_utilization,
            "ram_available_gb": metrics.ram_available_gb,
            "gpu_utilization": metrics.gpu_utilization,
            "vram_available_gb": metrics.vram_available_gb,
        }


if __name__ == "__main__":
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    async def main() -> None:
        settings = Settings()
        runtime = Runtime(settings)
        print("🚀 Worker Node starting up...")
        await runtime.start()
        print("📢 Node registered and running background loops. Press Ctrl+C to stop.")
        try:
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            pass
        finally:
            await runtime.stop()

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 Node shutting down gracefully.")
        sys.exit(0)
