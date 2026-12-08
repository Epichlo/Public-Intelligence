"""The response surface these tests read, typed without naming the HTTP library.

Starlette's TestClient returns httpx's Response, or httpx2's when a newer FastAPI is
installed, and the two classes are unrelated to mypy. Helpers returned `Any` to type-check
under both (merge commit fe71826), which also let a misspelt attribute through. This
Protocol is what both classes provide and all these tests use.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol


class HTTPResponse(Protocol):
    """`status_code`, `text`, `headers` and `json()`, as httpx and httpx2 define them."""

    @property
    def status_code(self) -> int: ...

    @property
    def text(self) -> str: ...

    @property
    def headers(self) -> Mapping[str, str]: ...

    def json(self, **kwargs: Any) -> Any: ...
