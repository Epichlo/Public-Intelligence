"""A nonce inside the replay window is never evicted to make room.

- M-fb3982bb4d / M-ca56fe7e41: when the 4096-entry cache was full, `claim` evicted
  the oldest nonce whether or not its request could still be replayed. Above about
  68 req/s (or with several Schedulers sharing one node), a captured request became
  replayable again inside its 30 s window.

Now expired entries go first. A cache still full of live ones refuses the new
request (503) rather than forget one that could be replayed. That fails closed.
"""

from __future__ import annotations

import time

import pytest
from pi_shared.mesh_protocol import MAX_CLOCK_SKEW_SECONDS, MeshRequestError, NonceCache


def test_a_live_nonce_is_not_evicted_to_make_room() -> None:
    cache = NonceCache(capacity=2)
    now = time.time()
    assert cache.claim("a", now)
    assert cache.claim("b", now)
    with pytest.raises(MeshRequestError) as refused:
        cache.claim("c", now)
    assert refused.value.status == 503
    assert not cache.claim("a", now), "a live nonce was forgotten and can be replayed"


def test_expired_nonces_make_room() -> None:
    cache = NonceCache(capacity=2)
    now = time.time()
    stale = now - MAX_CLOCK_SKEW_SECONDS - 1
    assert cache.claim("old-1", stale)
    assert cache.claim("old-2", stale)
    assert cache.claim("new", now)
    assert not cache.claim("new", now)
