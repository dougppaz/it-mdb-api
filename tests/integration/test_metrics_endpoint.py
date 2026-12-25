import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client import REGISTRY

from it_mdb_api.main import app


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.mark.asyncio
async def test_metrics_endpoint_serves_prometheus_text():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "version=" in response.headers["content-type"]
    assert "# TYPE http_requests_total counter" in response.text


@pytest.mark.asyncio
async def test_metrics_route_absent_from_openapi_schema():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/openapi.json")

    assert "/metrics" not in response.json()["paths"]
    assert "/health" in response.json()["paths"]


@pytest.mark.asyncio
async def test_scrape_is_not_recorded_as_handler():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.get("/metrics")
        await ac.get("/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/metrics", "method": "GET", "status": "2xx"},
        )
        is None
    )


@pytest.mark.asyncio
async def test_http_requests_total_records_handler_method_and_grouped_status():
    transport = ASGITransport(app=app)
    before = sample(
        "http_requests_total",
        handler="/health",
        method="GET",
        status="2xx",
    )

    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.get("/health")

    assert (
        sample("http_requests_total", handler="/health", method="GET", status="2xx")
        == before + 1
    )


@pytest.mark.asyncio
async def test_request_duration_recorded_in_both_histograms():
    transport = ASGITransport(app=app)
    before_low = sample(
        "http_request_duration_seconds_count", handler="/health", method="GET"
    )
    before_high = sample("http_request_duration_highr_seconds_count")

    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.get("/health")

    assert (
        sample("http_request_duration_seconds_count", handler="/health", method="GET")
        == before_low + 1
    )
    assert sample("http_request_duration_highr_seconds_count") == before_high + 1


@pytest.mark.asyncio
async def test_request_and_response_sizes_recorded():
    transport = ASGITransport(app=app)
    before_request = sample("http_request_size_bytes_sum", handler="/health")
    before_response = sample("http_response_size_bytes_sum", handler="/health")
    before_request_count = sample("http_request_size_bytes_count", handler="/health")
    before_response_count = sample("http_response_size_bytes_count", handler="/health")

    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.get("/health")

    assert (
        sample("http_request_size_bytes_count", handler="/health")
        == before_request_count + 1
    )
    assert (
        sample("http_response_size_bytes_count", handler="/health")
        == before_response_count + 1
    )
    assert sample("http_request_size_bytes_sum", handler="/health") >= before_request
    assert sample("http_response_size_bytes_sum", handler="/health") > before_response


@pytest.mark.asyncio
async def test_metrics_use_unprefixed_library_names():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.get("/health")
        response = await ac.get("/metrics")

    body = response.text
    assert "# TYPE http_requests_total counter" in body
    assert "it_mdb_api_http_requests_total" not in body
    assert "it_mdb_api_" not in body
