"""Retrying GET for the sync and async clients."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping

import httpx

USER_AGENT = "ca-sales-tax (+https://github.com/sebbers/ca-sales-tax)"
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class ServiceUnavailableError(Exception):
    """A remote service could not be reached or kept failing after retries."""


def _delay(attempt: int, backoff: float) -> float:
    return float(backoff * (2**attempt))


def _should_retry(resp: httpx.Response) -> bool:
    return resp.status_code in RETRY_STATUSES


def get(
    client: httpx.Client, url: str, params: Mapping[str, str], *, retries: int, backoff: float, service: str
) -> httpx.Response:
    last: Exception | str = ""
    for attempt in range(retries + 1):
        try:
            resp = client.get(url, params=params)
        except httpx.TransportError as e:
            last = e
        else:
            if not _should_retry(resp):
                return resp
            last = f"HTTP {resp.status_code}"
        if attempt < retries:
            time.sleep(_delay(attempt, backoff))
    raise ServiceUnavailableError(f"{service} unavailable after {retries + 1} attempts: {last}")


async def aget(
    client: httpx.AsyncClient,
    url: str,
    params: Mapping[str, str],
    *,
    retries: int,
    backoff: float,
    service: str,
) -> httpx.Response:
    last: Exception | str = ""
    for attempt in range(retries + 1):
        try:
            resp = await client.get(url, params=params)
        except httpx.TransportError as e:
            last = e
        else:
            if not _should_retry(resp):
                return resp
            last = f"HTTP {resp.status_code}"
        if attempt < retries:
            await asyncio.sleep(_delay(attempt, backoff))
    raise ServiceUnavailableError(f"{service} unavailable after {retries + 1} attempts: {last}")
