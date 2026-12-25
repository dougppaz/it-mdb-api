# it-mdb-api

A cached, multi-language REST API for retrieving movie and TV show titles from IMDb and TMDB with async queue processing and request coalescing.

---

## Prerequisites

- **Python** (managed via [asdf-vm](https://asdf-vm.com/): check `.tool-versions`)
- **Poetry** (package manager)
- **Redis** (optional if using `fakeredis` for local development/testing)

---

## Installation

1. Install dependencies using Poetry:
   ```bash
   python3 -m poetry install
   ```

2. Configure environment variables (create a `.env` file or export them):
   ```bash
   cp .env.example .env
   ```

---

## Environment Variables

| Variable | Description | Default |
| --- | --- | --- |
| `APP_NAME` | Application name | `it-mdb-api` |
| `APP_ENV` | Application environment (`development`, `production`) | `development` |
| `APP_DEBUG` | Enable debug mode | `true` |
| `REDIS_URL` | Redis connection string for cache | `redis://localhost:6379/0` |
| `QUEUE_REDIS_URL` | Redis connection string for queue/background tasks | `redis://localhost:6379/1` |
| `USE_FAKE_REDIS` | Use in-memory `fakeredis` instead of real Redis (ideal for local testing) | `false` |
| `TMDB_API_READ_ACCESS_TOKEN` | TMDB API Read Access Token (Bearer token for upstream calls) | `""` |
| `WORKER_METRICS_PORT` | TCP port where the worker serves Prometheus metrics; unset disables worker instrumentation | unset (disabled) |

---

## How to Run

### Standard Mode (Production / Real Redis)
Start the development server using Uvicorn via Poetry:
```bash
python3 -m poetry run uvicorn it_mdb_api.main:app --reload
```
And run the worker in a separate terminal:
```bash
python3 -m poetry run python3 -m it_mdb_api.worker
```

### Local Development with Unified Runner (`run.py`)
For local development and testing, you can run both the HTTP API server and the Background Worker concurrently in a **single Python process** using `run.py`:
```bash
python3 -m poetry run python3 run.py
```

> **⚠️ Important Notice on `run.py` & `fakeredis`:**
> `run.py` and `fakeredis` (`USE_FAKE_REDIS=true`) are designed **strictly for local development and testing**. Because `fakeredis` operates purely in-memory, running them in the same Python process allows the API and worker to share the same Redis state. **This solution must NOT be used in production environments**, where a standalone Redis instance/cluster and separate worker processes/containers are required.

### Running with Docker Compose

You can easily spin up the API, Worker, and a Redis instance using Docker. This setup automatically builds the production-ready Docker image with multi-stage builds.

1. Review and adjust environment variables in `.docker.env` if needed.
2. Run the services in detached mode:
   ```bash
   docker-compose up --build -d
   ```
3. Access the API on `http://localhost:8000`.

To view the logs from all services, run:
```bash
docker-compose logs -f
```

To shut down the services:
```bash
docker-compose down
```

---

## Metrics

The API serves Prometheus metrics at `GET /metrics`: public, not listed in the OpenAPI schema, and
excluded from its own instrumentation, so a scrape never shows up in `http_requests_total`. The worker
serves its own metrics on `WORKER_METRICS_PORT`, because `prometheus_client` is per process and a
counter written by the worker is invisible to the API.

Set `WORKER_METRICS_PORT` to enable the worker listener and its recording. Without it the worker runs
with instrumentation off and opens no socket.

### API metrics (`api:8000`)

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `http_requests_total` | counter | `handler`, `method`, `status` | Requests per route template, status grouped as `2xx`, `3xx`, `4xx`, `5xx` |
| `http_request_duration_seconds` | histogram | `handler`, `method` | Request latency, low-resolution buckets |
| `http_request_duration_highr_seconds` | histogram | - | Request latency, high-resolution buckets |
| `http_request_size_bytes` | summary | `handler` | Incoming request body size |
| `http_response_size_bytes` | summary | `handler` | Outgoing response body size |
| `cache_requests_total` | counter | `resource_type`, `result` | Cache lookups; `result` is `hit`, `miss` or `not_found` (a cached 404) |
| `queue_tasks_enqueued_total` | counter | `queue` | Tasks the API pushed to a worker queue |
| `queue_wait_seconds` | histogram | `queue` | Seconds a request waited for its resource to become ready |
| `queue_wait_timeouts_total` | counter | `queue` | Waits that ended in a `504` |
| `queue_depth` | gauge | `queue` | Tasks pending in the queue, refreshed every 30 seconds |

`resource_type` is `movie`, `tvshow` or `search`. `queue` is the Redis list name: `tasks:movies`,
`tasks:tvshows` or `tasks:search`.

### Worker metrics (`worker:9101`)

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `upstream_requests_total` | counter | `operation`, `outcome` | Upstream calls; `outcome` is `success`, `not_found` or `error` |
| `upstream_request_duration_seconds` | histogram | `operation` | Upstream call latency |

`operation` is `tmdb_movie`, `imdb_movie`, `tmdb_tvshow`, `imdb_tvshow` or `tmdb_search`.

### Scraping both targets

```yaml
scrape_configs:
  - job_name: it-mdb-api
    static_configs:
      - targets: ["api:8000"]
  - job_name: it-mdb-worker
    static_configs:
      - targets: ["worker:9101"]
```

---

## How to Test

Run the test suite using `pytest`:
```bash
python3 -m poetry run pytest
```
