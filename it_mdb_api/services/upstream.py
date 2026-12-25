import asyncio
import functools
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from definitions.parsers.imdb_movie import parse as parse_imdb_movie
from definitions.parsers.imdb_tvshow import parse as parse_imdb_tvshow
from definitions.parsers.tmdb_movie import parse as parse_tmdb_movie
from definitions.parsers.tmdb_search import parse as parse_tmdb_search
from definitions.parsers.tmdb_tvshow import parse as parse_tmdb_tvshow
from it_mdb_api.metrics import record_upstream_call
from it_mdb_api.settings import settings


def _instrument(
    operation: str,
) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
    """Record the outcome and duration of an upstream call without changing what it raises."""

    def decorator(
        func: Callable[..., Awaitable[Any]],
    ) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            try:
                result = await func(*args, **kwargs)
            except LookupError:
                record_upstream_call(
                    operation, "not_found", time.perf_counter() - started
                )
                raise
            except Exception:
                record_upstream_call(operation, "error", time.perf_counter() - started)
                raise
            record_upstream_call(operation, "success", time.perf_counter() - started)
            return result

        return wrapper

    return decorator


class UpstreamClient:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is not None:
            return self._client
        return httpx.AsyncClient(timeout=10.0)

    @_instrument("tmdb_movie")
    async def fetch_tmdb_movie(self, tmdb_id: int, language: str = "en-US") -> dict:
        movie_url = f"https://api.themoviedb.org/3/movie/{tmdb_id}"
        ext_url = f"https://api.themoviedb.org/3/movie/{tmdb_id}/external_ids"
        headers = {
            "Authorization": f"Bearer {settings.tmdb.tmdb_api_read_access_token}",
            "accept": "application/json",
        }
        params = {"language": language}

        client = await self._get_client()
        # Close client if created locally and not passed in
        should_close = self._client is None
        try:
            movie_resp, ext_resp = await asyncio.gather(
                client.get(movie_url, headers=headers, params=params),
                client.get(ext_url, headers=headers),
                return_exceptions=True,
            )
        finally:
            if should_close:
                await client.aclose()

        if isinstance(movie_resp, Exception):
            raise movie_resp

        if movie_resp.status_code == 404:
            raise LookupError(f"TMDB movie {tmdb_id} not found")

        movie_resp.raise_for_status()
        raw_movie_data = movie_resp.json()

        if not isinstance(ext_resp, Exception) and ext_resp.status_code == 200:
            raw_ext_data = ext_resp.json()
        else:
            raw_ext_data = {}

        return parse_tmdb_movie({"movie": raw_movie_data, "external_ids": raw_ext_data})

    @_instrument("imdb_movie")
    async def fetch_imdb_movie(self, imdb_id: str, language: str = "en") -> dict:
        url = f"https://api.themoviedb.org/3/find/{imdb_id}"
        headers = {
            "Authorization": f"Bearer {settings.tmdb.tmdb_api_read_access_token}",
            "accept": "application/json",
        }
        params = {"external_source": "imdb_id", "language": language}

        client = await self._get_client()
        should_close = self._client is None
        try:
            response = await client.get(url, headers=headers, params=params)
        finally:
            if should_close:
                await client.aclose()

        if response.status_code == 404:
            raise LookupError(f"IMDb movie {imdb_id} not found")

        response.raise_for_status()
        raw_data = response.json()
        movie_results = raw_data.get("movie_results", [])
        if not movie_results:
            raise LookupError(f"IMDb movie {imdb_id} not found in TMDB find results")

        return parse_imdb_movie({"find": raw_data, "imdb_id": imdb_id})

    @_instrument("tmdb_tvshow")
    async def fetch_tmdb_tvshow(self, tmdb_id: int, language: str = "en-US") -> dict:
        tv_url = f"https://api.themoviedb.org/3/tv/{tmdb_id}"
        ext_url = f"https://api.themoviedb.org/3/tv/{tmdb_id}/external_ids"
        headers = {
            "Authorization": f"Bearer {settings.tmdb.tmdb_api_read_access_token}",
            "accept": "application/json",
        }
        params = {"language": language}

        client = await self._get_client()
        should_close = self._client is None
        try:
            tv_resp, ext_resp = await asyncio.gather(
                client.get(tv_url, headers=headers, params=params),
                client.get(ext_url, headers=headers),
                return_exceptions=True,
            )
        finally:
            if should_close:
                await client.aclose()

        if isinstance(tv_resp, Exception):
            raise tv_resp

        if tv_resp.status_code == 404:
            raise LookupError(f"TMDB TV show {tmdb_id} not found")

        tv_resp.raise_for_status()
        raw_tv_data = tv_resp.json()

        if not isinstance(ext_resp, Exception) and ext_resp.status_code == 200:
            raw_ext_data = ext_resp.json()
        else:
            raw_ext_data = {}

        return parse_tmdb_tvshow({"tv": raw_tv_data, "external_ids": raw_ext_data})

    @_instrument("imdb_tvshow")
    async def fetch_imdb_tvshow(self, imdb_id: str, language: str = "en") -> dict:
        url = f"https://api.themoviedb.org/3/find/{imdb_id}"
        headers = {
            "Authorization": f"Bearer {settings.tmdb.tmdb_api_read_access_token}",
            "accept": "application/json",
        }
        params = {"external_source": "imdb_id", "language": language}

        client = await self._get_client()
        should_close = self._client is None
        try:
            response = await client.get(url, headers=headers, params=params)
        finally:
            if should_close:
                await client.aclose()

        if response.status_code == 404:
            raise LookupError(f"IMDb TV show {imdb_id} not found")

        response.raise_for_status()
        raw_data = response.json()
        tv_results = raw_data.get("tv_results", [])
        if not tv_results:
            raise LookupError(f"IMDb TV show {imdb_id} not found in TMDB find results")

        return parse_imdb_tvshow({"find": raw_data, "imdb_id": imdb_id})

    @_instrument("tmdb_search")
    async def fetch_tmdb_search(self, q: str, language: str = "en-US") -> list:
        search_url = "https://api.themoviedb.org/3/search/multi"
        headers = {
            "Authorization": f"Bearer {settings.tmdb.tmdb_api_read_access_token}",
            "accept": "application/json",
        }
        params = {"query": q, "language": language}

        client = await self._get_client()
        should_close = self._client is None
        try:
            search_resp = await client.get(search_url, headers=headers, params=params)
            search_resp.raise_for_status()
            raw_search_data = search_resp.json()

            results = raw_search_data.get("results", [])
            ext_tasks = []
            ext_meta = []

            for item in results:
                media_type = item.get("media_type")
                if media_type not in ("movie", "tv"):
                    continue
                tmdb_id = item.get("id")
                if tmdb_id is None:
                    continue
                ext_url = f"https://api.themoviedb.org/3/{'movie' if media_type == 'movie' else 'tv'}/{tmdb_id}/external_ids"
                ext_tasks.append(client.get(ext_url, headers=headers))
                ext_meta.append((tmdb_id, media_type))

            external_ids_map = {}
            if ext_tasks:
                ext_resps = await asyncio.gather(*ext_tasks, return_exceptions=True)
                for (tmdb_id, _), ext_resp in zip(ext_meta, ext_resps):
                    if (
                        not isinstance(ext_resp, Exception)
                        and ext_resp.status_code == 200
                    ):
                        external_ids_map[tmdb_id] = ext_resp.json()

            return parse_tmdb_search(
                {
                    "search": raw_search_data,
                    "external_ids": external_ids_map,
                }
            )
        finally:
            if should_close:
                await client.aclose()
