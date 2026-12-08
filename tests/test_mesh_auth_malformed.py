"""pi_shared.mesh_auth.open_envelope raises ONE exception type for any bad input.

Audit finding M-eabf29d96f: json.loads of bytes that are not UTF-8 raises
UnicodeDecodeError, and a deeply nested document raises RecursionError. Neither is
a JSONDecodeError, so both escaped as non-MeshAuthError exceptions -- out of the
Scheduler's verification path, which only handles MeshAuthError, and before any
key was consulted, so this is pre-authentication input.
"""

from __future__ import annotations

import pytest
from pi_shared.mesh_auth import PURPOSE_HEARTBEAT, MeshAuthError, open_envelope

_DEPTH = 1_000_000


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b'{"v": "\xff"}', id="not-utf8"),
        pytest.param("[" * _DEPTH + "]" * _DEPTH, id="deeply-nested"),
    ],
)
def test_malformed_envelopes_are_mesh_auth_errors(raw: object) -> None:
    with pytest.raises(MeshAuthError):
        open_envelope(raw, node_id="node-a", token="t", purpose=PURPOSE_HEARTBEAT)  # type: ignore[arg-type]
