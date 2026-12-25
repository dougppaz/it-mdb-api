import asyncio
import os
import socket

import httpx
import pytest
import respx
from httpx import Response
from prometheus_client import REGISTRY

import it_mdb_api.services.cache as cache_module
from it_mdb_api import metrics
from it_mdb_api.services.cache import CacheService
from it_mdb_api.services.queue import QueueService
from it_mdb_api.settings import settings
from it_mdb_api.worker import Worker, start_metrics_from_settings


@pytest.fixture(autouse=True)
def reset_worker_state(monkeypatch):
    os.environ["USE_FAKE_REDIS"] = "true"
    cache_module._shared_fake_server = None
    monkeypatch.setattr(settings.metrics, "worker_metrics_port", None)
    yield
    os.environ.pop("USE_FAKE_REDIS", None)
    metrics.enable_worker_metrics(None)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_worker_metrics_server_serves_when_port_configured(monkeypatch):
    port = free_port()
    monkeypatch.setattr(settings.metrics, "worker_metrics_port", port)

    assert start_metrics_from_settings() == port

    response = httpx.get(f"http://127.0.0.1:{port}/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "upstream_requests_total" in response.text
    assert metrics.worker_metrics_enabled() is True


def test_worker_opens_no_listener_without_port(monkeypatch):
    port = free_port()
    monkeypatch.setattr(settings.metrics, "worker_metrics_port", None)

    assert start_metrics_from_settings() is None
    assert metrics.worker_metrics_enabled() is False
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"http://127.0.0.1:{port}/metrics", timeout=0.5)


@pytest.mark.asyncio
@respx.mock
async def test_worker_keeps_consuming_when_metrics_port_is_busy(monkeypatch):
    with socket.socket() as taken:
        taken.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        taken.bind(("0.0.0.0", 0))
        taken.listen(1)
        busy_port = taken.getsockname()[1]
        monkeypatch.setattr(settings.metrics, "worker_metrics_port", busy_port)

        assert start_metrics_from_settings() is None

    respx.get("https://api.themoviedb.org/3/movie/550").mock(
        return_value=Response(
            200,
            json={
                "id": 550,
                "title": "Fight Club",
                "release_date": "1999-10-15",
                "poster_path": "/poster.jpg",
                "backdrop_path": "/backdrop.jpg",
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/550/external_ids").mock(
        return_value=Response(200, json={"id": 550, "imdb_id": "tt0137523"})
    )

    queue = QueueService()
    cache = CacheService()
    resource_key = "movie:tmdb:550:en-US"
    await queue.enqueue_task(
        "tasks:movies",
        {"tmdb_id": 550, "language": "en-US", "resource_key": resource_key},
    )
    before = sample(
        "upstream_requests_total", operation="tmdb_movie", outcome="success"
    )

    worker = Worker(queue_name="tasks:movies")

    async def stop_after_one_task():
        for _ in range(20):
            if await cache.get(resource_key) is not None:
                break
            await asyncio.sleep(0.05)
        worker.stop()

    worker_task = asyncio.create_task(worker.run())
    await asyncio.create_task(stop_after_one_task())
    worker_task.cancel()
    try:
        await worker_task
    except asyncio.CancelledError:
        pass

    assert (await cache.get(resource_key))["title"] == "Fight Club"
    assert (
        sample("upstream_requests_total", operation="tmdb_movie", outcome="success")
        == before + 1
    )
