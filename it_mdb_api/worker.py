import asyncio
import json
import logging

from it_mdb_api.metrics import enable_worker_metrics, start_worker_metrics_server
from it_mdb_api.services.cache import CacheService
from it_mdb_api.services.queue import QueueService, get_queue_redis_client
from it_mdb_api.services.upstream import UpstreamClient
from it_mdb_api.settings import settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("it-mdb-worker")


def start_metrics_from_settings() -> int | None:
    """Start the worker metrics listener when a port is configured, else stay silent."""
    port = settings.metrics.worker_metrics_port
    if port is None:
        return None
    enable_worker_metrics(port)
    return start_worker_metrics_server(port)


class Worker:
    def __init__(self, queue_name: str | list[str] | None = None):
        if queue_name is None:
            queue_name = ["tasks:movies", "tasks:tvshows", "tasks:search"]
        self.queue_name = queue_name
        self.cache_service = CacheService()
        self.queue_service = QueueService()
        self.upstream_client = UpstreamClient()
        self.running = False

    async def run(self):
        self.running = True
        logger.info("Worker started, listening on queue: %s", self.queue_name)
        client = get_queue_redis_client()
        queues = (
            [self.queue_name] if isinstance(self.queue_name, str) else self.queue_name
        )

        while self.running:
            try:
                result = await client.blpop(queues, timeout=1)
                if not result:
                    continue

                _, raw_payload = result
                payload = json.loads(raw_payload)
                q = payload.get("q")
                tmdb_id = payload.get("tmdb_id")
                imdb_id = payload.get("imdb_id")
                language = payload.get("language", "en-US")
                resource_key = payload.get("resource_key")
                resource_type = payload.get("resource_type", "movie")
                if resource_key and resource_key.startswith("tvshow:"):
                    resource_type = "tvshow"
                elif resource_key and resource_key.startswith("search:"):
                    resource_type = "search"

                if resource_type == "search":
                    logger.info(
                        "Processing task for search query: %s (lang: %s)", q, language
                    )
                elif resource_type == "tvshow":
                    if tmdb_id is not None:
                        logger.info(
                            "Processing task for TMDB TV show ID: %s (lang: %s)",
                            tmdb_id,
                            language,
                        )
                    else:
                        logger.info(
                            "Processing task for IMDb TV show ID: %s (lang: %s)",
                            imdb_id,
                            language,
                        )
                else:
                    if tmdb_id is not None:
                        logger.info(
                            "Processing task for TMDB movie ID: %s (lang: %s)",
                            tmdb_id,
                            language,
                        )
                    else:
                        logger.info(
                            "Processing task for IMDb movie ID: %s (lang: %s)",
                            imdb_id,
                            language,
                        )

                try:
                    if resource_type == "search":
                        data = await self.upstream_client.fetch_tmdb_search(
                            q, language=language
                        )
                    elif resource_type == "tvshow":
                        if tmdb_id is not None:
                            data = await self.upstream_client.fetch_tmdb_tvshow(
                                tmdb_id, language=language
                            )
                        else:
                            data = await self.upstream_client.fetch_imdb_tvshow(
                                imdb_id, language=language
                            )
                    else:
                        if tmdb_id is not None:
                            data = await self.upstream_client.fetch_tmdb_movie(
                                tmdb_id, language=language
                            )
                        else:
                            data = await self.upstream_client.fetch_imdb_movie(
                                imdb_id, language=language
                            )
                    await self.cache_service.set(resource_key, data, ttl=86400)
                    await self.queue_service.publish_ready(resource_key)
                    logger.info("Successfully cached and notified for %s", resource_key)
                except LookupError:
                    identifier = (
                        q
                        if q is not None
                        else (tmdb_id if tmdb_id is not None else imdb_id)
                    )
                    logger.warning("Resource %s not found on upstream", identifier)
                    await self.cache_service.set(
                        resource_key, {"error": "Not found"}, ttl=300
                    )
                    await self.queue_service.publish_ready(resource_key)
                except Exception as e:  # noqa: BLE001
                    identifier = (
                        q
                        if q is not None
                        else (tmdb_id if tmdb_id is not None else imdb_id)
                    )
                    logger.error("Error processing task for %s: %s", identifier, e)

            except asyncio.CancelledError:
                break
            except Exception as e:  # noqa: BLE001
                logger.error("Worker loop error: %s", e)
                await asyncio.sleep(1)

    def stop(self):
        self.running = False
        logger.info("Stopping worker...")


async def main():
    import argparse

    parser = argparse.ArgumentParser(description="Run the IT MDB Worker")
    parser.add_argument(
        "--queues",
        nargs="+",
        help="List of queues to consume",
        default=["tasks:movies", "tasks:tvshows", "tasks:search"],
    )
    args = parser.parse_args()

    start_metrics_from_settings()

    worker = Worker(queue_name=args.queues)
    try:
        await worker.run()
    except KeyboardInterrupt:
        worker.stop()


if __name__ == "__main__":
    asyncio.run(main())
