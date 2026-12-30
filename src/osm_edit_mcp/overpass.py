"""Shared public Overpass transport; never rotates mirrors on rate limiting."""

import asyncio
import time
from collections import OrderedDict
from copy import deepcopy
from typing import Any, Awaitable, Callable

import httpx

from .config import config, provider_host
from .discovery_errors import DiscoveryError, retry_after
from .http_client import get_public_client


def _valid_element(item: Any) -> bool:
    """Validate common fields before an invalid result can be shared or cached."""
    if (
        not isinstance(item, dict)
        or item.get("type") not in ("node", "way", "relation")
        or type(item.get("id")) is not int
        or item["id"] <= 0
        or ("center" in item and not isinstance(item["center"], dict))
    ):
        return False
    tags = item.get("tags", {})
    return isinstance(tags, dict) and all(
        isinstance(key, str) and isinstance(value, str) for key, value in tags.items()
    )


class OverpassExecutor:
    """Serialize requests, retry at most twice, cache only complete responses."""

    def __init__(
        self,
        endpoint: str | None = None,
        client_factory: Callable[[], httpx.AsyncClient] = get_public_client,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        wall_clock: Callable[[], float] = time.time,
        clock: Callable[[], float] = time.monotonic,
        ttl: float = 30,
        cache_size: int = 32,
        total_timeout: float = 35,
    ) -> None:
        self.endpoint = endpoint or config.osm_overpass_url
        provider_host(self.endpoint)
        self.client_factory = client_factory
        self.sleep, self.wall_clock, self.clock = sleep, wall_clock, clock
        self.ttl, self.cache_size = ttl, cache_size
        self.total_timeout = total_timeout
        self.cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self.gate = asyncio.Semaphore(1)
        self.blocked_until = 0.0

    async def execute(self, query: str) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                self._execute(query, self.clock() + self.total_timeout),
                timeout=self.total_timeout,
            )
        except asyncio.TimeoutError as exc:
            raise DiscoveryError(
                "Overpass time budget exceeded (including queue); retry later",
                "upstream_timeout",
                retryable=True,
            ) from exc

    async def _execute(self, query: str, deadline: float) -> dict[str, Any]:
        async with self.gate:
            cached = self.cache.get(query)
            if cached and cached[0] > self.clock():
                self.cache.move_to_end(query)
                return deepcopy(cached[1])
            remaining = self.blocked_until - self.clock()
            if remaining > 0:
                raise DiscoveryError(
                    "Overpass is cooling down; retry later",
                    "rate_limited",
                    retryable=True,
                    retry_after_seconds=remaining,
                )
            async with self.client_factory() as client:
                retried_duplicate = False
                for attempt in range(3):
                    try:
                        response = await asyncio.wait_for(
                            client.post(
                                self.endpoint, data={"data": query}, timeout=30
                            ),
                            timeout=30,
                        )
                    except (httpx.TransportError, asyncio.TimeoutError):
                        if attempt == 2:
                            raise
                        await self.sleep(2**attempt)
                        continue
                    if response.status_code in (429, 502, 503, 504):
                        delay = float(2**attempt)
                        value = response.headers.get("Retry-After")
                        requested = retry_after(value, self.wall_clock())
                        if requested is not None:
                            delay = max(delay, requested)
                        # Persist the cooldown even when this call fails or is
                        # cancelled. A queued agent must not bypass Retry-After.
                        if requested is not None or response.status_code == 429:
                            self.blocked_until = max(
                                self.blocked_until, self.clock() + delay
                            )
                        # Do not shorten a server cooldown to fit our wait budget.
                        if delay > 30 or self.clock() + delay >= deadline:
                            raise DiscoveryError(
                                f"Overpass Retry-After {delay:g}s exceeds the remaining "
                                "retry wait budget; retry later",
                                "rate_limited",
                                retryable=True,
                                retry_after_seconds=delay,
                            )
                        if attempt == 2:
                            response.raise_for_status()
                        await self.sleep(delay)
                        continue
                    response.raise_for_status()
                    try:
                        data = response.json()
                    except ValueError as exc:
                        if b"::duplicate_query" in response.content:
                            # Our queries declare a 25-second execution window.
                            # Wait for the dispatcher to expire the earlier request.
                            requested = retry_after(
                                response.headers.get("Retry-After"), self.wall_clock()
                            )
                            delay = max(26.0, requested or 0.0)
                            if requested is not None:
                                self.blocked_until = max(
                                    self.blocked_until, self.clock() + requested
                                )
                            if (
                                not retried_duplicate
                                and attempt < 2
                                and delay <= 30
                                and self.clock() + delay < deadline
                            ):
                                retried_duplicate = True
                                await self.sleep(delay)
                                continue
                            raise DiscoveryError(
                                "Overpass is suppressing an identical query; retry later",
                                "duplicate_query",
                                retryable=True,
                                retry_after_seconds=delay,
                            ) from exc
                        raise DiscoveryError(
                            "Overpass returned a non-JSON response; retry later",
                            "invalid_upstream_response",
                            retryable=True,
                        ) from exc
                    if (
                        not isinstance(data, dict)
                        or data.get("remark")
                        or not isinstance(data.get("elements"), list)
                        or not isinstance(data.get("osm3s", {}), dict)
                        or not all(_valid_element(item) for item in data["elements"])
                    ):
                        raise DiscoveryError(
                            "Overpass returned an incomplete or invalid result; "
                            "retry later",
                            "invalid_upstream_response",
                            retryable=True,
                        )
                    self.cache[query] = (self.clock() + self.ttl, deepcopy(data))
                    self.cache.move_to_end(query)
                    while len(self.cache) > self.cache_size:
                        self.cache.popitem(last=False)
                    return data
        raise RuntimeError("Overpass retry budget exhausted")


# Share one cache, concurrency gate and Retry-After cooldown per server.
overpass = OverpassExecutor()
