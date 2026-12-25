import socket

import httpx
import pytest
from prometheus_client import REGISTRY

from it_mdb_api import metrics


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
