"""An untagged model name and its `:latest` tag are one entry in the memo.

M-e4cf10bf52: /infer keys the memo on the name the caller sent (`mistral`), and the
catalogue refresh invalidates the name Ollama lists (`mistral:latest`). They are one
model to Ollama, so a digest change invalidated nothing a caller had stored under
the short name, and the old weights' answer kept being served.
"""

from node.core.completion_cache import CompletionCache


def test_invalidating_the_listed_tag_drops_an_entry_stored_under_the_short_name() -> None:
    cache = CompletionCache()
    cache.insert("mistral", "hi", "old weights", cache.generation("mistral"))
    assert cache.lookup("mistral", "hi") == "old weights"
    assert cache.invalidate_model("mistral:latest") == 1
    assert cache.lookup("mistral", "hi") is None
    assert cache.lookup("mistral:latest", "hi") is None


def test_a_generation_taken_under_the_short_name_is_stale_after_the_tag_moves() -> None:
    cache = CompletionCache()
    generation = cache.generation("mistral")
    cache.invalidate_model("mistral:latest")  # the digest changed mid-generation
    cache.insert("mistral", "hi", "old weights", generation)
    assert cache.lookup("mistral", "hi") is None


def test_other_tags_and_namespaced_names_stay_distinct() -> None:
    cache = CompletionCache()
    cache.insert("mistral:7b", "hi", "seven", cache.generation("mistral:7b"))
    cache.insert("library/mistral", "hi", "namespaced", cache.generation("library/mistral"))
    cache.insert("host:5000/mistral", "hi", "registry", cache.generation("host:5000/mistral"))
    assert cache.invalidate_model("mistral:latest") == 0
    assert cache.lookup("mistral:7b", "hi") == "seven"
    assert cache.lookup("library/mistral:latest", "hi") == "namespaced"
    assert cache.lookup("host:5000/mistral:latest", "hi") == "registry"


def test_lookup_and_insert_share_one_key_of_tag_prompt_and_cap() -> None:
    """Merge guard: audit resolved the tag in `lookup`, dev added `max_tokens` to
    the key. Each side alone keyed lookup differently from insert, so every entry
    was written and never read. The key is `(_tag(model), prompt, max_tokens,
    temperature, scope)` on both paths (temperature since M-cfea309e1b, the
    requester's scope since D22)."""
    cache = CompletionCache()
    cache.insert("mistral", "hi", "capped", cache.generation("mistral"), max_tokens=7)
    assert cache.lookup("mistral", "hi", max_tokens=7) == "capped"
    assert cache.lookup("mistral:latest", "hi", max_tokens=7) == "capped"
    assert cache.lookup("mistral", "hi") is None
    assert cache.lookup("mistral", "hi", max_tokens=8) is None
    cache.insert("mistral:latest", "hi", "uncapped", cache.generation("mistral"))
    assert cache.lookup("mistral", "hi") == "uncapped"
    assert list(cache.entries) == [
        ("mistral:latest", "hi", 7, None, None),
        ("mistral:latest", "hi", None, None, None),
    ]
    assert cache.invalidate_model("mistral") == 2
    assert cache.bytes_used == 0
