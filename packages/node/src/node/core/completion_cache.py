"""Exact-prompt completion memoization with bounded LRU eviction.

This replaced a character-level radix trie that split each prompt into a
"cached prefix" plus suffix and sent only the suffix to Ollama. That was
unsound for generation: a shared text prefix does not give the model the
continuation's context, and an exact repeat -- the one case the trie
matched completely -- computed its suffix as EMPTY, so a repeated question
reached Ollama as an empty prompt and the node served whatever came back.

Memoizing whole completions keyed by (model tag, whole prompt) has neither
defect: a hit is a question already answered, served verbatim; a miss sends
the prompt through unchanged.

Two properties worth knowing before building on this:

- Scope is the HTTP `POST /infer` route only, non-streaming requests. The
  mesh server (`clients/mesh_inference_server.py`) deliberately bypasses it:
  mesh traffic includes the Scheduler's dispatch and canary probes, which
  must reach Ollama to measure anything.
- The memo is per requester (D22): the key includes the request's
  `cache_scope`, and the route memoises nothing for a request without one.
  Every relayed request carries the node's one token, so without a scope one
  tenant was served another's stored answer.
- Identical (model, prompt) pairs are served verbatim WITHOUT contacting
  Ollama. Anything whose job is to test the model -- integrity probes,
  canaries, benchmarks -- must therefore never send a repeatable prompt:
  append a unique per-probe nonce, or the memo answers instead of the GPU.
  This is not hypothetical -- the Scheduler's shipped canary prompts are
  public constants, so a repeatable probe against THIS route measures the
  memo, not the model.
"""

import time
from collections import OrderedDict
from collections.abc import Callable
from typing import NamedTuple


class _Entry(NamedTuple):
    completion: str
    inserted_at: float


def _tag(model: str) -> str:
    """The name Ollama resolves `model` to: a name with no tag means `:latest`.

    /infer keys on the name the caller sent, and the catalogue refresh invalidates
    the name Ollama lists. `mistral` and `mistral:latest` are one model, so an entry
    stored as `mistral` survived the invalidation of `mistral:latest` and kept
    serving the old weights' answer after the digest changed (M-e4cf10bf52).
    """
    name = model.rsplit("/", 1)[-1]
    return model if ":" in name else f"{model}:latest"


class CompletionCache:
    """Bounded LRU map of (model tag, full prompt) to final completion text.

    The model is part of the key, not an afterthought: two models see
    identical literal prompts routinely, and keyed on text alone the second
    model would be served the first model's completion under its own name.

    Entries older than `ttl_seconds` are misses and are dropped on lookup.
    The tag is mutable -- `ollama pull mistral:latest` swaps the digest
    behind an unchanged name -- so the TTL bounds how wrong the memo can be
    between refreshes, and `invalidate_model` drops a tag precisely when the
    refresh loop observes its digest change.
    """

    def __init__(
        self,
        capacity: int = 500,
        max_bytes: int = 32 * 1024 * 1024,
        ttl_seconds: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the CompletionCache.

        Args:
            capacity: Maximum number of memoized completions before eviction.
            max_bytes: Approximate byte budget across all entries (prompt +
                completion text). BOTH bounds are enforced after every insert:
                entries are few but prompts are unbounded, so entry count alone
                let ~500 x 200KB pin ~100MB on a host chosen for its RAM, with
                eviction firing only on insert #501.
            ttl_seconds: Maximum age of a memoized completion; 0 disables
                memoization entirely (every lookup is a miss).
            clock: Monotonic time source, injectable for tests.
        """
        self.capacity = capacity
        self.max_bytes = max_bytes
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        # Recency is encoded by position, not by a timestamp: least-recently-used
        # first, most-recently-used last. A wall clock cannot be used here --
        # it can step backwards under NTP correction. (The clock IS consulted
        # for TTL expiry, where an interval is what matters.)
        self.entries: OrderedDict[tuple[str, str, int | None, float | None, str | None], _Entry] = (
            OrderedDict()
        )
        # Approximate footprint: len(model) + len(prompt) + len(completion) per
        # entry. Not exact object size -- close enough to bound the thing it is
        # bounding, which is prompt/completion TEXT, the only unbounded part.
        self.bytes_used = 0
        # Bumped by invalidate_model. A request takes its model's generation when it
        # misses and inserts with it, so a generation that was running when the tag's
        # digest changed cannot memoise the old weights' answer (M-d3d6bc4d17).
        self._generations: dict[str, int] = {}

    def generation(self, model: str) -> int:
        """The current generation of `model`; pass it to `insert`."""
        return self._generations.get(_tag(model), 0)

    def _entry_bytes(self, model: str, prompt: str, completion: str) -> int:
        return len(model) + len(prompt) + len(completion)

    def lookup(
        self,
        model: str,
        prompt: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
        scope: str | None = None,
    ) -> str | None:
        """Return the memoized completion for this exact model, prompt, cap and
        temperature, or None.

        The cap is part of the key: a completion generated under `max_tokens=7` is
        not the answer to the same prompt asked without one, nor the reverse. So is
        the temperature: a greedy (`0`) answer is not a default-sampling one. And so
        is the requester's `scope` (D22): tenant B is never served tenant A's answer.

        An entry older than the TTL is dropped and reported as a miss.
        """
        if self.ttl_seconds <= 0:
            return None

        model = _tag(model)
        key = (model, prompt, max_tokens, temperature, scope)
        entry = self.entries.get(key)
        if entry is None:
            return None

        if self._clock() - entry.inserted_at > self.ttl_seconds:
            del self.entries[key]
            self.bytes_used -= self._entry_bytes(model, prompt, entry.completion)
            return None

        self.entries.move_to_end(key)
        return entry.completion

    def insert(
        self,
        model: str,
        prompt: str,
        completion: str,
        generation: int | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        scope: str | None = None,
    ) -> None:
        """Memoize a completed generation, evicting the oldest entry if over capacity.

        An empty or whitespace-only completion is never stored. Ollama maps a
        transient empty generation to "" and returns normally; memoized, that
        would poison the prompt forever -- every later caller, including
        whatever recovery probe came looking after the canary quarantined the
        node for empty answers, would be served the same cached "". Treated as
        a miss instead: this caller still receives it unchanged.

        popitem(last=False) takes the front of the ordering in O(1).
        """
        if self.ttl_seconds <= 0:
            return
        if not completion.strip():
            return
        model = _tag(model)
        if generation is not None and generation != self.generation(model):
            return
        key = (model, prompt, max_tokens, temperature, scope)
        # A re-insert replaces the entry, so its old bytes leave the count; adding
        # without subtracting drifted bytes_used up and evicted early (M-68c86fda3b).
        previous = self.entries.pop(key, None)
        if previous is not None:
            self.bytes_used -= self._entry_bytes(model, prompt, previous.completion)
        self.entries[key] = _Entry(completion=completion, inserted_at=self._clock())
        self.bytes_used += self._entry_bytes(model, prompt, completion)
        # Enforce BOTH bounds after every insert, LRU-oldest first. A single
        # entry larger than the whole budget is inserted and immediately
        # evicted -- the same outcome as refusing it: never memoized.
        while self.entries and (
            len(self.entries) > self.capacity or self.bytes_used > self.max_bytes
        ):
            evicted_key, evicted = self.entries.popitem(last=False)
            self.bytes_used -= self._entry_bytes(evicted_key[0], evicted_key[1], evicted.completion)

    def invalidate_model(self, model: str) -> int:
        """Drop every memoized completion for one model tag; return how many."""
        model = _tag(model)
        self._generations[model] = self.generation(model) + 1
        stale = [key for key in self.entries if key[0] == model]
        for key in stale:
            entry = self.entries.pop(key)
            self.bytes_used -= self._entry_bytes(key[0], key[1], entry.completion)
        return len(stale)
