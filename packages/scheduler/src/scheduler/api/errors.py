"""Error bodies on the OpenAI-compatible chat and model routes.

OpenAI clients read `error.message`. FastAPI's default body is `{"detail": ...}`,
so the official SDK reported `Error code: 503 - {'detail': ...}` and tools that
show `error.message` showed nothing. These handlers add the `error` object and
leave `detail`, the status code and the headers exactly as they were, so nothing
already reading this API changes. See specs/openai-shaped-errors.md.

Only the chat and model routes get the `error` object. Everything else answers in
FastAPI's own shape. That includes `/v1/batch`, whose refusals are pinned to carry
`detail` and nothing else, so that a 501 can never be read as a batch, and
`/v1/credentials`, which is the operator's and not a client's.

On every route, a validation error names the location, type and reason and never
repeats the client's value back. FastAPI's default echoes it as `detail[].input`, and
a non-finite number there (`NaN`, `Infinity`, `1e999`, all of which Python's JSON
parser accepts) cannot be encoded, so a bad request became a 500
(tests/test_non_finite_numbers_are_a_422.py).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler

# Starlette's base class, through FastAPI's own re-export: the Scheduler declares
# fastapi and not starlette, and tests/test_declared_dependencies.py holds it to that.
# FastAPI re-exports it without listing it in __all__, so strict mypy (no implicit
# re-export) needs this one narrow ignore; the import is the same object either way.
from fastapi.exceptions import (  # type: ignore[attr-defined]
    RequestValidationError,
    StarletteHTTPException,
)
from fastapi.responses import JSONResponse, Response

GATEWAY_PREFIXES = ("/v1/chat/", "/v1/models")


def error_type(status_code: int) -> str:
    """OpenAI's error `type` for an HTTP status."""
    if status_code in (401, 403):
        return "authentication_error"
    if status_code == 429:
        return "rate_limit_error"
    if status_code >= 500:
        return "server_error"
    return "invalid_request_error"


def _envelope(
    status_code: int, message: str, param: str | None = None, code: str | None = None
) -> dict[str, Any]:
    return {"message": message, "type": error_type(status_code), "code": code, "param": param}


class GatewayError(StarletteHTTPException):
    """An HTTP error that also names OpenAI's `code` and `param`.

    For the refusals a client branches on rather than reads, such as
    `model_not_found` (decision D16). `detail` and the status behave as on any
    other HTTPException.
    """

    def __init__(
        self, status_code: int, detail: str, *, code: str, param: str | None = None
    ) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.param = param


def stream_error_event(status_code: int, message: str) -> str:
    """One SSE event telling a requester their stream failed after it opened.

    The same `error` object as a refused request, on its own in the event, which is
    what OpenAI sends and what its SDKs raise on. The status is only used to pick
    `type`; the response's own status went out with the headers.
    """
    return f"data: {json.dumps({'error': _envelope(status_code, message)})}\n\n"


async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
    if not request.url.path.startswith(GATEWAY_PREFIXES):
        return await http_exception_handler(request, exc)
    # The message is the detail and nothing more: this must not disclose anything
    # the body did not already carry (test_errors_do_not_leak_internals.py).
    message = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": _envelope(
                exc.status_code,
                message,
                param=getattr(exc, "param", None),
                code=getattr(exc, "code", None),
            ),
            "detail": exc.detail,
        },
        headers=exc.headers,
    )


def client_safe_errors(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each error as `type`, `loc` and `msg` only.

    Drops `input` (the client's own value, possibly non-finite and unencodable),
    `ctx` (which can hold the raised exception object) and `url`.
    """
    return [
        {
            "type": str(error.get("type", "")),
            "loc": [
                part if isinstance(part, str | int) else str(part) for part in error.get("loc", ())
            ],
            "msg": str(error.get("msg", "")),
        }
        for error in errors
    ]


async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
    errors = client_safe_errors(exc.errors())
    if not request.url.path.startswith(GATEWAY_PREFIXES):
        return JSONResponse(status_code=422, content={"detail": errors})
    first = errors[0] if errors else {}
    # ("body", "messages", 0, "role") -> "messages.0.role"; the leading segment
    # names where the value came from, not the field.
    location = [str(part) for part in first.get("loc", ())]
    param = ".".join(location[1:]) or None
    reason = str(first.get("msg", "Invalid request"))
    message = f"{param}: {reason}" if param else reason
    return JSONResponse(
        status_code=422,
        content={"error": _envelope(422, message, param), "detail": errors},
    )


def install_openai_error_handlers(app: FastAPI) -> None:
    """Register the two handlers on `app`."""
    app.add_exception_handler(StarletteHTTPException, _http_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_error)  # type: ignore[arg-type]
