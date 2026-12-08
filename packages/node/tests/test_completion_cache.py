"""Exact-prompt completion memoization on the /infer route.

This replaces a character-level radix trie that split each prompt into a
"cached prefix" plus suffix and sent only the suffix to Ollama. Splitting
was unsound for generation: a shared text prefix does not give the model
the continuation's context, and an exact repeat -- the one case the trie
matched completely -- computed its suffix as EMPTY, so the second asking
of "What is the capital of France?" reached Ollama as an empty prompt.
The tests below pin the replacement: an exact repeat is served from the
memo without touching Ollama, and every near-overlap prompt goes through
INTACT.
"""

from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from node.core.completion_cache import CompletionCache
from node.main import app


def _ollama_returning(text: str) -> AsyncMock:
    """An OllamaClient double whose generate() returns `text` as the completion."""
    client = AsyncMock()
    response = MagicMock(spec=["model", "response"])
    response.model = "llama3-8b"
    response.response = text
    client.generate.return_value = response
    return client


def _post_infer(client: TestClient, prompt: str, model: str = "llama3-8b") -> dict[str, object]:
    # One requester throughout: the memo is per requester and an unscoped request is
    # never memoised (D22), which would make every test here pass for the wrong reason.
    response = client.post(
        "/infer", json={"model": model, "prompt": prompt, "cache_scope": "one-requester"}
    )
    assert response.status_code == 200
    body: dict[str, object] = response.json()
    return body


# --- the cache itself --------------------------------------------------------


def test_lookup_miss_returns_none_and_insert_hit_returns_completion() -> None:
    cache = CompletionCache()

    assert cache.lookup("llama3-8b", "What is 2+2?") is None

    cache.insert("llama3-8b", "What is 2+2?", "4")
    assert cache.lookup("llama3-8b", "What is 2+2?") == "4"
    # A different prompt is a miss even though they share a long text prefix.
    assert cache.lookup("llama3-8b", "What is 2+2? Answer in words.") is None


def test_the_same_prompt_on_two_models_is_two_entries() -> None:
    """Prompt alone must not be the key.

    Two models see identical literal prompts all the time; keyed on text
    only, the second model was served the first model's completion under
    its own name.
    """
    cache = CompletionCache()
    cache.insert("llama3-8b", "What is the capital of France?", "Paris")
    cache.insert("mistral-7b", "What is the capital of France?", "La ville de Paris")

    assert cache.lookup("llama3-8b", "What is the capital of France?") == "Paris"
    assert cache.lookup("mistral-7b", "What is the capital of France?") == ("La ville de Paris")


def test_eviction_is_bounded_by_capacity_in_lru_order() -> None:
    cache = CompletionCache(capacity=2)

    cache.insert("m", "a", "1")
    cache.insert("m", "b", "2")
    assert cache.lookup("m", "a") == "1"  # refresh 'a'
    cache.insert("m", "c", "3")  # evicts 'b', the least recently used

    assert cache.lookup("m", "b") is None
    assert cache.lookup("m", "a") == "1"
    assert cache.lookup("m", "c") == "3"

    cache.insert("m", "d", "4")  # evicts 'a', refreshed above but now oldest
    assert cache.lookup("m", "a") is None
    assert len(cache.entries) == 2


# --- the route ---------------------------------------------------------------


def test_exact_repeat_is_served_without_calling_ollama() -> None:
    ollama = _ollama_returning("Paris")
    with (
        patch("node.main.Runtime", return_value=AsyncMock()),
        TestClient(app) as client,
    ):
        app.state.ollama_client = ollama
        app.state.completion_cache = CompletionCache()

        first = _post_infer(client, "What is the capital of France?", "llama3-8b")
        second = _post_infer(client, "What is the capital of France?", "llama3-8b")

    # One question asked twice reaches Ollama exactly once.
    assert ollama.generate.await_count == 1
    assert first["response"] == "Paris"
    assert second["response"] == "Paris"


def test_the_same_prompt_for_a_different_model_is_not_a_hit() -> None:
    """Route-level pin of the multi-model collision: model is part of the key."""
    ollama = AsyncMock()

    def _response(text: str) -> MagicMock:
        r = MagicMock(spec=["model", "response"])
        r.model = "whichever"
        r.response = text
        return r

    ollama.generate.side_effect = [_response("Paris"), _response("La ville de Paris")]
    with (
        patch("node.main.Runtime", return_value=AsyncMock()),
        TestClient(app) as client,
    ):
        app.state.ollama_client = ollama
        app.state.completion_cache = CompletionCache()

        llama = _post_infer(client, "What is the capital of France?", "llama3-8b")
        mistral = _post_infer(client, "What is the capital of France?", "mistral-7b")

    # The identical prompt for a different model must reach Ollama again,
    # and each answer must come back under its own request.
    assert ollama.generate.await_count == 2
    assert llama["response"] == "Paris"
    assert mistral["response"] == "La ville de Paris"


def test_near_overlap_prompt_is_sent_through_intact() -> None:
    ollama = _ollama_returning("answer")
    with (
        patch("node.main.Runtime", return_value=AsyncMock()),
        TestClient(app) as client,
    ):
        app.state.ollama_client = ollama
        app.state.completion_cache = CompletionCache()

        _post_infer(client, "What is 2+2?", "llama3-8b")
        _post_infer(client, "What is 2+2? Answer in words.", "llama3-8b")

    # The second question is NOT a hit and is NOT truncated to its shared
    # prefix or its tail: Ollama sees exactly what the caller asked.
    prompts_sent = [call.args[0].prompt for call in ollama.generate.call_args_list]
    assert prompts_sent == ["What is 2+2?", "What is 2+2? Answer in words."]


def test_an_empty_generation_is_not_memoized() -> None:
    """One transient empty generation must not poison its prompt forever.

    generate() maps an empty Ollama response to "" and returns normally.
    Memoized, the prompt would serve "" forever -- including to whatever
    recovery probe came looking -- with no way back. An empty completion is
    treated as a miss: returned to THIS caller unchanged, never stored, so
    the next identical question reaches Ollama again.
    """
    ollama = _ollama_returning("")
    with (
        patch("node.main.Runtime", return_value=AsyncMock()),
        TestClient(app) as client,
    ):
        app.state.ollama_client = ollama
        app.state.completion_cache = CompletionCache()

        first = _post_infer(client, "score me")
        second = _post_infer(client, "score me")

    # Both calls reach Ollama: "" is not an answer worth remembering.
    assert ollama.generate.await_count == 2
    assert first["response"] == ""
    assert second["response"] == ""


def test_insert_rejects_whitespace_only_completions() -> None:
    cache = CompletionCache()
    cache.insert("m", "p", "   \n\t")
    cache.insert("m", "p", "")
    assert cache.lookup("m", "p") is None


def test_ttl_expiry_serves_a_miss_after_the_window() -> None:
    """A memo older than the TTL is a miss, however exact the prompt was."""
    now = [1000.0]
    cache = CompletionCache(ttl_seconds=10.0, clock=lambda: now[0])

    cache.insert("m", "p", "stale answer")
    assert cache.lookup("m", "p") == "stale answer"  # fresh

    now[0] += 11.0
    assert cache.lookup("m", "p") is None  # expired -> miss, entry dropped


def test_ttl_zero_disables_the_memo() -> None:
    cache = CompletionCache(ttl_seconds=0)
    cache.insert("m", "p", "answer")
    assert cache.lookup("m", "p") is None


def test_invalidate_model_drops_only_that_models_entries() -> None:
    """`ollama pull mistral:latest` swapping a digest must drop THAT tag only."""
    cache = CompletionCache()
    cache.insert("mistral:latest", "q", "old-mistral")
    cache.insert("llama3:latest", "q", "llama")

    dropped = cache.invalidate_model("mistral:latest")

    assert dropped == 1
    assert cache.lookup("mistral:latest", "q") is None
    assert cache.lookup("llama3:latest", "q") == "llama"
    assert cache.invalidate_model("mistral:latest") == 0


def test_byte_budget_evicts_down_under_the_budget() -> None:
    """Capacity bounds entries; the byte budget bounds memory.

    A GPU host chosen for RAM reasons cannot afford 500 distinct ~200KB
    prompts pinning ~100MB forever -- eviction fired only on insert #501,
    so an idle node never released anything. A few huge prompts must evict
    LRU entries until under budget immediately.
    """
    cache = CompletionCache(capacity=500, max_bytes=2048)

    cache.insert("m", "prompt-1", "x" * 1500)  # ~1516 bytes, fits
    assert cache.lookup("m", "prompt-1") == "x" * 1500

    cache.insert("m", "prompt-2", "y" * 1500)  # over budget -> prompt-1 evicted
    assert cache.lookup("m", "prompt-1") is None
    assert cache.lookup("m", "prompt-2") == "y" * 1500

    cache.insert("m", "prompt-3", "z" * 1500)  # evicts prompt-2
    assert cache.lookup("m", "prompt-2") is None
    assert cache.lookup("m", "prompt-3") == "z" * 1500

    assert cache.bytes_used <= cache.max_bytes


def test_an_entry_larger_than_the_whole_budget_is_never_stored() -> None:
    """A single completion bigger than the entire budget must not thrash."""
    cache = CompletionCache(max_bytes=128)
    cache.insert("m", "p", "x" * 4096)

    assert cache.lookup("m", "p") is None
    assert not cache.entries
    assert cache.bytes_used == 0


def test_default_byte_budget_is_thirty_two_mib() -> None:
    assert CompletionCache().max_bytes == 32 * 1024 * 1024
