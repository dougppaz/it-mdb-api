from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

from it_mdb_api.api.v1.endpoints import router as v1_router

app = FastAPI(
    title="it-mdb-api",
    description="A cached, multi-language REST API for retrieving movie and TV show titles from IMDb and TMDB",
    version="0.2.0",
)

app.include_router(v1_router)

instrumentator = Instrumentator(excluded_handlers=["/metrics"]).instrument(app)
instrumentator.expose(app, include_in_schema=False)


@app.get("/health")
async def health_check():
    return {"status": "ok"}
