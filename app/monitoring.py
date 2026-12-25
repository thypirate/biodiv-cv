"""In-memory monitoring counters reported by /health.

Like the cache stats, these count since the process started. They answer two
questions an operator asks first: what share of requests failed, and which
upstream is failing. Redis and a metrics system are deliberately not required:
one replica can still be checked with curl.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

_status_classes = ("1xx", "2xx", "3xx", "4xx", "5xx")
_requests: Counter[str] = Counter()
_rate_limited = 0
_upstream_failures: Counter[str] = Counter()


def record_request(status_code: int) -> None:
    """Count one finished request. Health probes are not recorded."""
    global _rate_limited
    _requests[f"{status_code // 100}xx"] += 1
    if status_code == 429:
        _rate_limited += 1


def record_upstream_failure(source: str) -> None:
    """Count one upstream call that ended in a 502 or 504 for the client."""
    _upstream_failures[source] += 1


def monitoring_stats() -> dict[str, Any]:
    """Request status classes, error rate and upstream failures since boot.

    `error_rate` is the share of counted requests that ended in 5xx; it is
    None before the first request. `upstream_failures` counts per source name
    (for example `gbif`) the calls that gave up with a 502 or 504. A call that
    failed and was answered from a stale cache is not an error for the client,
    so the cache `fallbacks` counter reports that case.
    """
    by_status = {code: _requests.get(code, 0) for code in _status_classes}
    total = sum(_requests.values())
    errors = by_status["5xx"]
    return {
        "requests_total": total,
        "by_status": by_status,
        "error_rate": round(errors / total, 3) if total else None,
        "rate_limited": _rate_limited,
        "upstream_failures_total": sum(_upstream_failures.values()),
        "upstream_failures": dict(sorted(_upstream_failures.items())),
    }
