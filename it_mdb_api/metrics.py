"""Prometheus metric definitions and recording helpers for it-mdb-api.

Recording is best-effort: a failure inside a helper is logged and swallowed, so
instrumentation never changes an HTTP response or a worker task outcome.
"""

import logging
from contextlib import contextmanager

from prometheus_client import Counter, Gauge, Histogram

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


@contextmanager
def _recording(what):
    try:
        yield
    except Exception:  # metrics must never break the caller
        logger.warning("Could not record %s metric", what, exc_info=True)


def record_cache_lookup(resource_type, result):
    with _recording("cache lookup"):
        cache_requests_total.labels(resource_type=resource_type, result=result).inc()


def record_task_enqueued(queue):
    with _recording("queue enqueue"):
        queue_tasks_enqueued_total.labels(queue=queue).inc()


def observe_queue_wait(queue, seconds):
    with _recording("queue wait"):
        queue_wait_seconds.labels(queue=queue).observe(seconds)


def record_wait_timeout(queue):
    with _recording("queue wait timeout"):
        queue_wait_timeouts_total.labels(queue=queue).inc()


async def refresh_queue_depth(client=None):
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
