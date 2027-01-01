"""Keep what a visitor typed out of the logs.

A search can appear in a query string, in a path (`/v1/marine/species/{name}`),
in an upstream URL or in an exception message. Libraries log all four, so their
loggers are limited here and the API writes its own request line, with the
route in place of the path.
"""

from __future__ import annotations

import logging
import sys
import traceback

access_log = logging.getLogger("cvbio.access")


def setup() -> None:
    # When a log line cannot be written, logging prints the record and its
    # exception to standard error, past every filter below.
    logging.raiseExceptions = False
    # At INFO, httpx logs each upstream URL in full.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Its warning for each refused request holds the path and the address. The
    # request line shows the 429.
    logging.getLogger("slowapi").setLevel(logging.ERROR)
    # Replaced by log_request(). A filter, because uvicorn may set the level later.
    logging.getLogger("uvicorn.access").addFilter(_reject)
    for name in ("uvicorn.error", "asyncio"):
        logging.getLogger(name).addFilter(_drop_exception_messages)
    logging.getLogger("asyncio").addFilter(_keep_first_line)

    if not access_log.handlers:
        # Standard output, as uvicorn does. Hosts show standard error as errors.
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        access_log.addHandler(handler)
        access_log.propagate = False


def log_request(method: str, route: str, status: int) -> None:
    try:
        access_log.info("%s %s %s", method, route, status)
    except Exception:  # noqa: BLE001, S110 - a log line must not break a request
        pass


def _reject(_record: logging.LogRecord) -> bool:
    return False


def _keep_first_line(record: logging.LogRecord) -> bool:
    """asyncio lists the failed task below its message, and the description of
    a task quotes its exception."""
    record.msg = record.getMessage().partition("\n")[0]
    record.args = ()
    return True


def _drop_exception_messages(record: logging.LogRecord) -> bool:
    """Log where an exception came from and its class, but not its message: a
    validation error, for one, quotes the value that it refused."""
    if record.exc_info and record.exc_info[1] is not None:
        record.exc_text = _format_exception(record.exc_info[1], set())
        record.exc_info = None
    return True


def _format_exception(exc: BaseException, seen: set[int]) -> str:
    seen.add(id(exc))
    earlier = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    related = [earlier, *(exc.exceptions if isinstance(exc, BaseExceptionGroup) else ())]
    parts = [_format_exception(other, seen) for other in related if other and id(other) not in seen]
    parts.append(
        "Traceback (most recent call last):\n"
        + "".join(traceback.format_tb(exc.__traceback__))
        + f"{type(exc).__module__}.{type(exc).__qualname__} (message not logged)"
    )
    return "\n\n".join(parts)
