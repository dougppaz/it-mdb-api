import os

import pytest
from prometheus_client import REGISTRY

import it_mdb_api.services.cache as cache_module
from it_mdb_api import metrics


@pytest.fixture(autouse=True)
def reset_fake_server():
    os.environ["USE_FAKE_REDIS"] = "true"
    cache_module._shared_fake_server = None
    yield
    os.environ.pop("USE_FAKE_REDIS", None)


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels)


@pytest.mark.parametrize("result", ["hit", "miss", "not_found"])
def test_record_cache_lookup_increments_each_result(result):
    before = sample("cache_requests_total", resource_type="movie", result=result) or 0.0

    metrics.record_cache_lookup("movie", result)

    assert sample("cache_requests_total", resource_type="movie", result=result) == (
        before + 1
    )


def test_record_cache_lookup_keeps_resource_types_apart():
    before_movie = (
        sample("cache_requests_total", resource_type="movie", result="miss") or 0.0
    )
    before_tvshow = (
        sample("cache_requests_total", resource_type="tvshow", result="miss") or 0.0
    )

    metrics.record_cache_lookup("movie", "miss")

    assert (
        sample("cache_requests_total", resource_type="movie", result="miss")
        == before_movie + 1
    )
    assert (
        sample("cache_requests_total", resource_type="tvshow", result="miss") or 0.0
    ) == before_tvshow


@pytest.mark.parametrize("queue", ["tasks:movies", "tasks:tvshows", "tasks:search"])
def test_record_task_enqueued_increments_counter_per_queue(queue):
    before = sample("queue_tasks_enqueued_total", queue=queue) or 0.0

    metrics.record_task_enqueued(queue)

    assert sample("queue_tasks_enqueued_total", queue=queue) == before + 1


def test_observe_queue_wait_records_count_and_sum():
    before_count = sample("queue_wait_seconds_count", queue="tasks:movies") or 0.0
    before_sum = sample("queue_wait_seconds_sum", queue="tasks:movies") or 0.0

    metrics.observe_queue_wait("tasks:movies", 1.5)

    assert sample("queue_wait_seconds_count", queue="tasks:movies") == before_count + 1
    assert sample("queue_wait_seconds_sum", queue="tasks:movies") == pytest.approx(
        before_sum + 1.5
    )


def test_record_wait_timeout_increments_counter_per_queue():
    before = sample("queue_wait_timeouts_total", queue="tasks:tvshows") or 0.0

    metrics.record_wait_timeout("tasks:tvshows")

    assert sample("queue_wait_timeouts_total", queue="tasks:tvshows") == before + 1


@pytest.mark.parametrize(
    "helper,args",
    [
        (metrics.record_cache_lookup, ("movie", "hit")),
        (metrics.record_task_enqueued, ("tasks:movies",)),
        (metrics.observe_queue_wait, ("tasks:movies", 1.0)),
        (metrics.record_wait_timeout, ("tasks:movies",)),
    ],
)
def test_recording_failure_never_reaches_the_caller(monkeypatch, helper, args):
    class ExplodingCounter:
        def labels(self, **labels):
            raise RuntimeError("registry unavailable")

    monkeypatch.setattr(metrics, "cache_requests_total", ExplodingCounter())
    monkeypatch.setattr(metrics, "queue_tasks_enqueued_total", ExplodingCounter())
    monkeypatch.setattr(metrics, "queue_wait_seconds", ExplodingCounter())
    monkeypatch.setattr(metrics, "queue_wait_timeouts_total", ExplodingCounter())

    helper(*args)


@pytest.mark.asyncio
async def test_refresh_queue_depth_sets_gauge_per_queue_and_uses_30s_interval():
    from it_mdb_api.services.queue import get_queue_redis_client

    client = get_queue_redis_client()
    await client.rpush("tasks:movies", "a", "b")
    await client.rpush("tasks:tvshows", "c")

    await metrics.refresh_queue_depth(client=client)

    assert metrics.QUEUE_DEPTH_REFRESH_SECONDS == 30
    assert sample("queue_depth", queue="tasks:movies") == 2
    assert sample("queue_depth", queue="tasks:tvshows") == 1
    assert sample("queue_depth", queue="tasks:search") == 0


@pytest.mark.asyncio
async def test_refresh_queue_depth_keeps_last_value_when_redis_fails():
    metrics.queue_depth.labels(queue="tasks:movies").set(7)

    class BrokenClient:
        async def llen(self, queue):
            raise ConnectionError("redis down")

        async def aclose(self):
            return None

    await metrics.refresh_queue_depth(client=BrokenClient())

    assert sample("queue_depth", queue="tasks:movies") == 7
