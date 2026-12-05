"""Ollama client implementation."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from typing import Any

import ollama
from pi_shared.locality import trust_env_for

from node.core.configuration import Settings
from node.models import InferenceRequest, InferenceResponse, ModelInfo

logger = logging.getLogger(__name__)


class OllamaError(Exception):
    """Exception raised for errors during Ollama communication or execution."""

    pass


def _options(request: InferenceRequest) -> dict[str, Any]:
    """Ollama's generation options for `request`: the token cap and the temperature.

    `max_tokens` is Ollama's `num_predict`; `temperature` is its own name. Neither is
    sent when absent, so the request keeps Ollama's own default rather than one
    invented here.
    """
    options: dict[str, Any] = {}
    if request.max_tokens is not None:
        options["num_predict"] = request.max_tokens
    if request.temperature is not None:
        options["temperature"] = request.temperature
    return {"options": options} if options else {}


class OllamaClient:
    """Client responsible for all interaction with the local Ollama server."""

    def __init__(self, settings: Settings, client: ollama.AsyncClient | None = None) -> None:
        """Initialize the OllamaClient.

        Args:
            settings: Loaded configuration settings.
            client: Optional pre-configured Ollama AsyncClient.
        """
        self.host = settings.ollama_host
        # ollama.AsyncClient passes extra kwargs to httpx, whose default here is no
        # timeout at all: a wedged Ollama hung every call through this client.
        # trust_env: a local Ollama is never reached through HTTP_PROXY (D21) --
        # through a corporate proxy the call broke and the prompt left the host.
        self.client = client or ollama.AsyncClient(
            host=self.host,
            timeout=settings.ollama_request_timeout_seconds,
            trust_env=trust_env_for(self.host),
        )
        self._health_timeout = settings.ollama_health_timeout_seconds
        # Resolved context lengths, keyed by model digest. `list()` is now called on
        # an interval rather than once at startup (see specs/truthful-model-catalogue.md),
        # and each entry it returns used to cost a follow-up `show()` -- an N+1 against
        # Ollama every refresh. The digest changes exactly when the model's content
        # does, so it is the correct key: a re-pull invalidates, a re-list does not.
        self._context_length_by_digest: dict[str, int] = {}

    async def _resolve_context_length(self, name: str, digest: str | None) -> int:
        """Return the model's context length, asking Ollama at most once per digest.

        Falls back to 2048 when `show()` fails or reports nothing usable. That
        fallback is deliberately *not* cached: it means "we do not know yet", and
        caching it would make one transient failure permanent for that digest.
        """
        if digest and digest in self._context_length_by_digest:
            return self._context_length_by_digest[digest]

        try:
            show_info = await self.client.show(name)
            if show_info.modelinfo:
                modelinfo = show_info.modelinfo
                # `<architecture>.context_length` first. A substring match took the
                # first key containing "context_length", which can be
                # `*.rope.scaling.original_context_length` (M-f5f68b32d2); after the
                # architecture's own key, only a key whose last segment is exactly
                # `context_length` counts.
                arch = modelinfo.get("general.architecture")
                keys = [f"{arch}.context_length"] if arch else []
                keys += [k for k in modelinfo if k.rsplit(".", 1)[-1] == "context_length"]
                for key in keys:
                    try:
                        context_length = int(modelinfo[key])
                    except (KeyError, ValueError, TypeError):
                        continue
                    if digest:
                        self._context_length_by_digest[digest] = context_length
                    return context_length
        except Exception as e:
            # Fall back to the default, but say so: a silent 2048 looks like a real answer.
            logger.warning("ollama show(%s) failed, assuming context length 2048: %s", name, e)

        return 2048

    async def list_models(self) -> list[ModelInfo]:
        """List all models currently hosted by the local Ollama server.

        Returns:
            list[ModelInfo]: List of model specifications.

        Raises:
            OllamaError: If communication with Ollama fails.
        """
        try:
            response = await self.client.list()
            models = []
            for model_data in response.models:
                name = model_data.model or "unknown"
                family = "unknown"

                if model_data.details:
                    family = model_data.details.family or "unknown"

                # Convert size from bytes to GB
                size_bytes = model_data.size or 0
                size_gb = float(size_bytes) / (1024**3)

                context_length = await self._resolve_context_length(
                    name, getattr(model_data, "digest", None)
                )

                models.append(
                    ModelInfo(
                        name=name,
                        size_gb=round(size_gb, 2),
                        family=family,
                        context_length=context_length,
                        # Carried so the runtime's refresh loop can tell a
                        # re-pull (digest moved behind an unchanged tag) from
                        # name stasis -- the completion memo invalidates on it.
                        digest=getattr(model_data, "digest", None),
                    )
                )
            return models
        except Exception as e:
            raise OllamaError(f"Failed to list models: {e}") from e

    async def generate(self, request: InferenceRequest) -> InferenceResponse:
        """Execute inference against a local model.

        Args:
            request: The prompt and target model specs.

        Returns:
            InferenceResponse: The generated model response.

        Raises:
            OllamaError: If the model is not found, generation fails,
                or connection fails.
        """
        try:
            response = await self.client.generate(
                model=request.model, prompt=request.prompt, **_options(request)
            )
            model_name = response.model or request.model
            resp_text = response.response or ""
            return InferenceResponse(model=model_name, response=resp_text)
        except ollama.ResponseError as e:
            if e.status_code == 404:
                raise OllamaError(
                    f"Model '{request.model}' was not found on the Ollama server."
                ) from e
            raise OllamaError(
                f"Ollama generation failed with status code {e.status_code}: {e.error}"
            ) from e
        except Exception as e:
            raise OllamaError(f"Ollama generation failed: {e}") from e

    async def generate_stream(self, request: InferenceRequest) -> AsyncGenerator[str, None]:
        """Execute streaming inference against a local model.

        Args:
            request: The prompt and target model specs.

        Yields:
            str: SSE formatted chunks.

        Raises:
            OllamaError: If the model is not found or connection/generation fails.
                An async generator runs nothing until first iterated, so these are
                raised by the first `__anext__`, not by the call (M-6cacc6bbdc).
        """
        try:
            stream = await self.client.generate(
                model=request.model, prompt=request.prompt, stream=True, **_options(request)
            )
        except ollama.ResponseError as e:
            if e.status_code == 404:
                raise OllamaError(
                    f"Model '{request.model}' was not found on the Ollama server."
                ) from e
            raise OllamaError(
                f"Ollama generation failed with status code {e.status_code}: {e.error}"
            ) from e
        except Exception as e:
            raise OllamaError(f"Ollama generation failed: {e}") from e

        # Ollama ends every complete reply with a `done: true` line. A stream that
        # stops without one was cut off, and must not reach the developer as an
        # answer or the host's ledger as served (specs/unfinished-reply-is-a-failure.md).
        finished = False
        try:
            async for chunk in stream:
                finished = bool(
                    chunk.get("done") if isinstance(chunk, dict) else getattr(chunk, "done", False)
                )
                if isinstance(chunk, dict):
                    data = json.dumps(chunk)
                else:
                    try:
                        data = chunk.model_dump_json()
                    except AttributeError:
                        try:
                            data = json.dumps(dict(chunk))
                        except (TypeError, ValueError):
                            resp_dict = {
                                "model": getattr(chunk, "model", request.model),
                                "response": getattr(chunk, "response", ""),
                                "done": getattr(chunk, "done", False),
                            }
                            data = json.dumps(resp_dict)
                yield f"data: {data}\n\n"
                if finished:
                    # Nothing follows `done`; a socket closed after it lost nothing.
                    break
        except ollama.ResponseError as e:
            # A streamed request is sent lazily, so a missing model's 404 arrives
            # here on first iteration, not at the await above (M-5a1a314fdf).
            if e.status_code == 404:
                raise OllamaError(
                    f"Model '{request.model}' was not found on the Ollama server."
                ) from e
            raise OllamaError(
                f"Ollama generation failed with status code {e.status_code}: {e.error}"
            ) from e
        except Exception as e:
            raise OllamaError(f"Ollama streaming generation failed: {e}") from e
        else:
            if not finished:
                raise OllamaError("Ollama's reply ended before it was finished (no `done` line).")
        finally:
            # Close the HTTP response now, however this ended -- a consumer that
            # stopped early otherwise left it to garbage collection (M-ea16cbd99e).
            aclose = getattr(stream, "aclose", None)
            if aclose is not None:
                await aclose()

    async def health(self) -> bool:
        """Check if the local Ollama server is running and healthy.

        Returns:
            bool: True if healthy and accessible, False otherwise.
        """
        try:
            await asyncio.wait_for(self.client.list(), timeout=self._health_timeout)
            return True
        except Exception:
            return False
