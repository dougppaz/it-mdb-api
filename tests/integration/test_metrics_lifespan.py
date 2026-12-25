import asyncio
import os

import pytest
from prometheus_client import REGISTRY

import it_mdb_api.services.cache as cache_module
from it_mdb_api.main import app
from it_mdb_api.services.queue import get_queue_redis_client


@pytest.fixture(autouse=True)
def reset_fake_server():
    os.environ["USE_FAKE_REDIS"] = "true"
    cache_module._shared_fake_server = None
    yield
    os.environ.pop("USE_FAKE_REDIS", None)


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels)


@pytest.mark.asyncio
async def test_lifespan_refreshes_queue_depth_and_stops_cleanly():
    client = get_queue_redis_client()
    await client.rpush("tasks:movies", "a", "b", "c")
    tasks_before = asyncio.all_tasks()

    async with app.router.lifespan_context(app):
        for _ in range(100):
            if sample("queue_depth", queue="tasks:movies") == 3:
                break
            await asyncio.sleep(0.01)

        assert sample("queue_depth", queue="tasks:movies") == 3
        assert sample("queue_depth", queue="tasks:tvshows") == 0
        assert sample("queue_depth", queue="tasks:search") == 0

    assert asyncio.all_tasks() - tasks_before == set()
