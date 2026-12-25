import os

import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client import REGISTRY

import it_mdb_api.services.cache as cache_module
from it_mdb_api.main import app
from it_mdb_api.services.cache import CacheService
from it_mdb_api.services.queue import QueueService


@pytest.fixture(autouse=True)
def reset_fake_server():
    os.environ["USE_FAKE_REDIS"] = "true"
    cache_module._shared_fake_server = None
    yield
    os.environ.pop("USE_FAKE_REDIS", None)


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def get(path):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        return await ac.get(path)


@pytest.mark.asyncio
async def test_cache_hit_increments_counter():
    cache = CacheService()
    await cache.set("movie:tmdb:550:en-US", {"id": "550", "title": "Fight Club"})
    before = sample("cache_requests_total", resource_type="movie", result="hit")

    response = await get("/v1/movies/550")

    assert response.status_code == 200
    assert response.json() == {"id": "550", "title": "Fight Club"}
    assert (
        sample("cache_requests_total", resource_type="movie", result="hit")
        == before + 1
    )


@pytest.mark.asyncio
async def test_cache_miss_increments_counter():
    before = sample("cache_requests_total", resource_type="movie", result="miss")

    response = await get("/v1/movies/550?timeout=1")

    assert response.status_code == 504
    assert (
        sample("cache_requests_total", resource_type="movie", result="miss")
        == before + 2
    )


@pytest.mark.asyncio
async def test_cached_not_found_increments_counter_and_returns_404():
    cache = CacheService()
    await cache.set("movie:tmdb:550:en-US", {"error": "Not found"})
    before = sample("cache_requests_total", resource_type="movie", result="not_found")

    response = await get("/v1/movies/550")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not found"}
    assert (
        sample("cache_requests_total", resource_type="movie", result="not_found")
        == before + 1
    )


@pytest.mark.parametrize(
    "path,resource_key,payload,resource_type",
    [
        (
            "/v1/movies/tt0137523",
            "movie:imdb:tt0137523:en",
            {"id": "550", "title": "Fight Club"},
            "movie",
        ),
        (
            "/v1/tvshows/1396",
            "tvshow:tmdb:1396:en-US",
            {"id": "1396", "title": "Breaking Bad"},
            "tvshow",
        ),
        (
            "/v1/search?q=matrix",
            "search:tmdb:matrix:en-US",
            [{"id": "603", "title": "The Matrix"}],
            "search",
        ),
    ],
)
@pytest.mark.asyncio
async def test_cache_hit_records_each_resource_type(
    path, resource_key, payload, resource_type
):
    cache = CacheService()
    await cache.set(resource_key, payload)
    before = sample("cache_requests_total", resource_type=resource_type, result="hit")

    response = await get(path)

    assert response.status_code == 200
    assert (
        sample("cache_requests_total", resource_type=resource_type, result="hit")
        == before + 1
    )


@pytest.mark.asyncio
async def test_enqueue_increments_queue_tasks_counter():
    before = sample("queue_tasks_enqueued_total", queue="tasks:movies")

    response = await get("/v1/movies/550?timeout=1")

    assert response.status_code == 504
    assert sample("queue_tasks_enqueued_total", queue="tasks:movies") == before + 1


@pytest.mark.parametrize(
    "path,queue",
    [
        ("/v1/tvshows/1396?timeout=1", "tasks:tvshows"),
        ("/v1/search?q=matrix&timeout=1", "tasks:search"),
    ],
)
@pytest.mark.asyncio
async def test_enqueue_uses_the_endpoint_queue_name(path, queue):
    before = sample("queue_tasks_enqueued_total", queue=queue)

    response = await get(path)

    assert response.status_code == 504
    assert sample("queue_tasks_enqueued_total", queue=queue) == before + 1


@pytest.mark.asyncio
async def test_wait_observes_queue_wait_duration():
    before = sample("queue_wait_seconds_count", queue="tasks:movies")

    response = await get("/v1/movies/550?timeout=1")

    assert response.status_code == 504
    assert sample("queue_wait_seconds_count", queue="tasks:movies") == before + 1


@pytest.mark.asyncio
async def test_wait_timeout_increments_counter_and_returns_504():
    before = sample("queue_wait_timeouts_total", queue="tasks:movies")

    response = await get("/v1/movies/550?timeout=1")

    assert response.status_code == 504
    assert response.json() == {"detail": "Gateway Timeout"}
    assert sample("queue_wait_timeouts_total", queue="tasks:movies") == before + 1


@pytest.mark.asyncio
async def test_held_dedup_lock_skips_enqueue_but_still_observes_wait():
    queue = QueueService()
    await queue.acquire_dedup_lock("movie:tmdb:550:en-US", ttl=60)
    before_enqueued = sample("queue_tasks_enqueued_total", queue="tasks:movies")
    before_wait = sample("queue_wait_seconds_count", queue="tasks:movies")

    response = await get("/v1/movies/550?timeout=1")

    assert response.status_code == 504
    assert sample("queue_tasks_enqueued_total", queue="tasks:movies") == before_enqueued
    assert sample("queue_wait_seconds_count", queue="tasks:movies") == before_wait + 1
