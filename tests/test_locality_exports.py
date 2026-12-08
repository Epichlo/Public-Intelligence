"""`pi_shared.locality.__all__` names every public name, and only those.

Both branches added this module; the audit branch's copy declares
`__all__ = ["host_is_local"]`. This branch's copy is a superset, so the merge
resolution is "take this file" (docs/MERGE_NOTES.md) -- which holds only while its
`__all__` keeps `host_is_local` and lists everything else it exports.
"""

from __future__ import annotations

import inspect

from pi_shared import locality


def test_all_lists_exactly_the_public_names() -> None:
    defined_here = {
        name
        for name, value in vars(locality).items()
        if not name.startswith("_")
        and (inspect.isfunction(value) or inspect.isclass(value))
        and value.__module__ == locality.__name__
    }
    assert set(locality.__all__) == defined_here
    assert len(locality.__all__) == len(set(locality.__all__))


def test_the_audit_branchs_export_is_kept() -> None:
    assert "host_is_local" in locality.__all__
