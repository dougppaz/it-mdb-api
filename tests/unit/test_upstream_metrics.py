import socket

import httpx
import pytest
import respx
from prometheus_client import REGISTRY

from it_mdb_api import metrics
from it_mdb_api.services.upstream import UpstreamClient


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.fixture(autouse=True)
def reset_worker_gate():
    metrics.enable_worker_metrics(None)
    yield
    metrics.enable_worker_metrics(None)


OPERATIONS = [
    "tmdb_movie",
    "imdb_movie",
    "tmdb_tvshow",
    "imdb_tvshow",
    "tmdb_search",
]


def test_recording_is_a_noop_while_disabled():
    before_total = sample(
        "upstream_requests_total", operation="tmdb_movie", outcome="success"
    )
    before_count = sample(
        "upstream_request_duration_seconds_count", operation="tmdb_movie"
    )

    metrics.record_upstream_call("tmdb_movie", "success", 0.5)

    assert not metrics.worker_metrics_enabled()
    assert (
        sample("upstream_requests_total", operation="tmdb_movie", outcome="success")
        == before_total
    )
    assert (
        sample("upstream_request_duration_seconds_count", operation="tmdb_movie")
        == before_count
    )


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("outcome", ["success", "not_found", "error"])
def test_recording_counts_each_operation_and_outcome(operation, outcome):
    metrics.enable_worker_metrics(9101)
    before_total = sample(
        "upstream_requests_total", operation=operation, outcome=outcome
    )
    before_count = sample(
        "upstream_request_duration_seconds_count", operation=operation
    )

    metrics.record_upstream_call(operation, outcome, 0.25)

    assert (
        sample("upstream_requests_total", operation=operation, outcome=outcome)
        == before_total + 1
    )
    assert (
        sample("upstream_request_duration_seconds_count", operation=operation)
        == before_count + 1
    )


@pytest.mark.parametrize(
    "operation,outcome",
    [("tmdb_movie", "success"), ("tmdb_tvshow", "not_found")],
)
def test_recording_keeps_operations_and_outcomes_apart(operation, outcome):
    metrics.enable_worker_metrics(9101)
    other_operation = "imdb_movie" if operation == "tmdb_movie" else "imdb_tvshow"
    before_other = sample(
        "upstream_requests_total", operation=other_operation, outcome=outcome
    )

    metrics.record_upstream_call(operation, outcome, 0.1)

    assert (
        sample("upstream_requests_total", operation=other_operation, outcome=outcome)
        == before_other
    )


def test_start_worker_metrics_server_serves_the_registry():
    metrics.enable_worker_metrics(0)

    port = metrics.start_worker_metrics_server(0)

    assert port and port > 0
    response = httpx.get(f"http://127.0.0.1:{port}/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "upstream_requests_total" in response.text


def test_start_worker_metrics_server_returns_none_when_the_port_is_busy():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as taken:
        taken.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        taken.bind(("0.0.0.0", 0))
        taken.listen(1)
        busy_port = taken.getsockname()[1]

        assert metrics.start_worker_metrics_server(busy_port) is None


TMDB = "https://api.themoviedb.org/3"


def movie_payload():
    return {
        "id": 550,
        "title": "Fight Club",
        "release_date": "1999-10-15",
        "poster_path": "/poster.jpg",
        "backdrop_path": "/backdrop.jpg",
    }


def tvshow_payload():
    return {
        "id": 1396,
        "name": "Breaking Bad",
        "first_air_date": "2008-01-20",
        "poster_path": "/poster.jpg",
        "backdrop_path": "/backdrop.jpg",
    }


def find_payload():
    return {
        "movie_results": [movie_payload()],
        "tv_results": [tvshow_payload()],
    }


def mock_success(operation):
    if operation in ("tmdb_movie", "imdb_movie"):
        respx.get(f"{TMDB}/movie/550").mock(
            return_value=httpx.Response(200, json=movie_payload())
        )
        respx.get(f"{TMDB}/movie/550/external_ids").mock(
            return_value=httpx.Response(200, json={"imdb_id": "tt0137523"})
        )
    if operation == "imdb_movie":
        respx.get(f"{TMDB}/find/tt0137523").mock(
            return_value=httpx.Response(200, json=find_payload())
        )
    if operation in ("tmdb_tvshow", "imdb_tvshow"):
        respx.get(f"{TMDB}/tv/1396").mock(
            return_value=httpx.Response(200, json=tvshow_payload())
        )
        respx.get(f"{TMDB}/tv/1396/external_ids").mock(
            return_value=httpx.Response(200, json={"imdb_id": "tt0903747"})
        )
    if operation == "imdb_tvshow":
        respx.get(f"{TMDB}/find/tt0903747").mock(
            return_value=httpx.Response(200, json=find_payload())
        )
    if operation == "tmdb_search":
        respx.get(f"{TMDB}/search/multi").mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 550,
                            "media_type": "movie",
                            "title": "Fight Club",
                            "release_date": "1999-10-15",
                            "poster_path": "/poster.jpg",
                            "backdrop_path": "/backdrop.jpg",
                        }
                    ]
                },
            )
        )
        respx.get(f"{TMDB}/movie/550/external_ids").mock(
            return_value=httpx.Response(200, json={"imdb_id": "tt0137523"})
        )


CALLS = {
    "tmdb_movie": lambda client: client.fetch_tmdb_movie(550, language="en-US"),
    "imdb_movie": lambda client: client.fetch_imdb_movie("tt0137523", language="en"),
    "tmdb_tvshow": lambda client: client.fetch_tmdb_tvshow(1396, language="en-US"),
    "imdb_tvshow": lambda client: client.fetch_imdb_tvshow("tt0903747", language="en"),
    "tmdb_search": lambda client: client.fetch_tmdb_search(
        "fight club", language="en-US"
    ),
}


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.asyncio
@respx.mock
async def test_successful_upstream_call_records_success_and_duration(operation):
    metrics.enable_worker_metrics(9101)
    mock_success(operation)
    before_total = sample(
        "upstream_requests_total", operation=operation, outcome="success"
    )
    before_count = sample(
        "upstream_request_duration_seconds_count", operation=operation
    )

    await CALLS[operation](UpstreamClient())

    assert (
        sample("upstream_requests_total", operation=operation, outcome="success")
        == before_total + 1
    )
    assert (
        sample("upstream_request_duration_seconds_count", operation=operation)
        == before_count + 1
    )


@pytest.mark.asyncio
@respx.mock
async def test_upstream_lookup_error_records_not_found_and_propagates():
    metrics.enable_worker_metrics(9101)
    respx.get(f"{TMDB}/movie/404").mock(return_value=httpx.Response(404))
    before = sample(
        "upstream_requests_total", operation="tmdb_movie", outcome="not_found"
    )

    with pytest.raises(LookupError):
        await UpstreamClient().fetch_tmdb_movie(404, language="en-US")

    assert (
        sample("upstream_requests_total", operation="tmdb_movie", outcome="not_found")
        == before + 1
    )


@pytest.mark.asyncio
@respx.mock
async def test_upstream_error_records_error_outcome():
    metrics.enable_worker_metrics(9101)
    respx.get(f"{TMDB}/movie/550").mock(return_value=httpx.Response(500))
    respx.get(f"{TMDB}/movie/550/external_ids").mock(return_value=httpx.Response(500))
    before = sample("upstream_requests_total", operation="tmdb_movie", outcome="error")

    with pytest.raises(httpx.HTTPStatusError):
        await UpstreamClient().fetch_tmdb_movie(550, language="en-US")

    assert (
        sample("upstream_requests_total", operation="tmdb_movie", outcome="error")
        == before + 1
    )
