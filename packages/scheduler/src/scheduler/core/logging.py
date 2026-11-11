"""Structured JSON logging configuration.

Sets up *structlog* for application code and bridges Python's standard-library
logging so that third-party libraries (uvicorn, FastAPI) also emit structured
JSON output.
"""

import logging
import sys

import structlog


def setup_logging(log_level: str) -> None:
    """Configure structured logging for the application."""
    level = log_level.upper()

    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.StackInfoRenderer(),
        structlog.dev.set_exc_info,
        structlog.processors.TimeStamper(fmt="iso"),
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            # Renders exc_info as an "exception" traceback string. Without it the
            # JSON line said `"exc_info": true` and carried no traceback (M-dbf95231b5).
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level)

    # `uvicorn scheduler.main:app` applies uvicorn's own logging config first, which
    # gives `uvicorn` and `uvicorn.access` plain-text handlers and propagate=False, so
    # their lines skipped the JSON formatter above (M-e2739c8002). Route them to it.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
