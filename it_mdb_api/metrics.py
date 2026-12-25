"""Prometheus metric definitions and recording helpers for it-mdb-api.

Recording is best-effort: a failure inside a helper is logged and swallowed, so
instrumentation never changes an HTTP response or a worker task outcome.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from prometheus_client import Counter, Gauge, Histogram, start_http_server

if TYPE_CHECKING:
    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

QUEUES = ("tasks:movies", "tasks:tvshows", "tasks:search")
QUEUE_DEPTH_REFRESH_SECONDS = 30

cache_requests_total = Counter(
    "cache_requests_total",
    "Cache lookups by resource type and result.",
    labelnames=("resource_type", "result"),
)

queue_tasks_enqueued_total = Counter(
    "queue_tasks_enqueued_total",
    "Tasks enqueued to a worker queue.",
    labelnames=("queue",),
)

queue_wait_seconds = Histogram(
    "queue_wait_seconds",
    "Seconds an API request spent waiting for a resource to become ready.",
    labelnames=("queue",),
    buckets=(0.1, 0.5, 1, 2.5, 5, 10, 30, 60),
)

queue_wait_timeouts_total = Counter(
    "queue_wait_timeouts_total",
    "Waits that timed out before the resource became ready.",
    labelnames=("queue",),
)

queue_depth = Gauge(
    "queue_depth",
    "Tasks pending in a worker queue.",
    labelnames=("queue",),
)


upstream_requests_total = Counter(
    "upstream_requests_total",
    "Upstream API calls by operation and outcome.",
    labelnames=("operation", "outcome"),
)

upstream_request_duration_seconds = Histogram(
    "upstream_request_duration_seconds",
    "Seconds an upstream API call took.",
    labelnames=("operation",),
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

_worker_metrics_enabled = False


@contextmanager
def _recording(what: str) -> Iterator[None]:
    try:
        yield
    except Exception:  # metrics must never break the caller
        logger.warning("Could not record %s metric", what, exc_info=True)


def record_cache_lookup(resource_type: str, result: str) -> None:
    with _recording("cache lookup"):
        cache_requests_total.labels(resource_type=resource_type, result=result).inc()


def record_task_enqueued(queue: str) -> None:
    with _recording("queue enqueue"):
        queue_tasks_enqueued_total.labels(queue=queue).inc()


def observe_queue_wait(queue: str, seconds: float) -> None:
    with _recording("queue wait"):
        queue_wait_seconds.labels(queue=queue).observe(seconds)


def record_wait_timeout(queue: str) -> None:
    with _recording("queue wait timeout"):
        queue_wait_timeouts_total.labels(queue=queue).inc()


async def refresh_queue_depth(client: Redis | None = None) -> None:
    """Set queue_depth from each queue's list length, keeping the last value on error."""
    from it_mdb_api.services.queue import get_queue_redis_client

    owned_client = client is None
    if owned_client:
        client = get_queue_redis_client()

    try:
        for queue in QUEUES:
            queue_depth.labels(queue=queue).set(await client.llen(queue))
    except Exception:  # the gauge keeps its previous value
        logger.warning("Could not refresh queue depth", exc_info=True)
    finally:
        if owned_client:
            await client.aclose()


def enable_worker_metrics(port: int | None) -> None:
    global _worker_metrics_enabled
    _worker_metrics_enabled = port is not None


def worker_metrics_enabled() -> bool:
    return _worker_metrics_enabled


def record_upstream_call(operation: str, outcome: str, seconds: float) -> None:
    if not _worker_metrics_enabled:
        return
    with _recording("upstream call"):
        upstream_requests_total.labels(operation=operation, outcome=outcome).inc()
        upstream_request_duration_seconds.labels(operation=operation).observe(seconds)


def start_worker_metrics_server(port: int) -> int | None:
    """Start the exposition server, returning the bound port or None when it cannot bind."""
    try:
        server, _thread = start_http_server(port)
    except OSError:
        logger.exception("Could not bind the worker metrics port %s", port)
        return None
    bound_port = server.server_address[1]
    logger.info("Worker metrics server listening on port %s", bound_port)
    return bound_port
