import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

from it_mdb_api.api.v1.endpoints import router as v1_router
from it_mdb_api.metrics import QUEUE_DEPTH_REFRESH_SECONDS, refresh_queue_depth

logger = logging.getLogger(__name__)


async def _refresh_queue_depth_forever() -> None:
    while True:
        await refresh_queue_depth()
        await asyncio.sleep(QUEUE_DEPTH_REFRESH_SECONDS)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    refresh_task = asyncio.create_task(_refresh_queue_depth_forever())
    try:
        yield
    finally:
        refresh_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await refresh_task


app = FastAPI(
    title="it-mdb-api",
    description="A cached, multi-language REST API for retrieving movie and TV show titles from IMDb and TMDB",
    version="0.3.0",
    lifespan=lifespan,
)

app.include_router(v1_router)

instrumentator = Instrumentator(excluded_handlers=["/metrics"]).instrument(app)
instrumentator.expose(app, include_in_schema=False)


@app.get("/health")
async def health_check():
    return {"status": "ok"}
