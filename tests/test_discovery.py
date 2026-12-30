"""Behavioral regressions for public place search; providers are mocked."""

import asyncio
from datetime import datetime, timezone
from typing import get_args
from unittest.mock import AsyncMock

import httpx
import pytest

from src.osm_edit_mcp import read_tools
from src.osm_edit_mcp.discovery_errors import DiscoveryError
from src.osm_edit_mcp.discovery_models import Category
from src.osm_edit_mcp.geocoding import NominatimExecutor
from src.osm_edit_mcp.nearby import CATEGORIES
from src.osm_edit_mcp.overpass import OverpassExecutor
from src.osm_edit_mcp.place_features import opening_state


def test_category_contract_covers_the_query_builder():
    assert set(get_args(Category)) == set(CATEGORIES)


@pytest.mark.asyncio
async def test_overpass_cooldown_survives_failure_and_allows_cached_results():
    now, calls = [0.0], []

    def handler(request):
        calls.append(request.content)
        if b"cached" in request.content:
            return httpx.Response(200, json={"elements": []})
        return httpx.Response(429, headers={"Retry-After": "300"})

    executor = OverpassExecutor(
        clock=lambda: now[0],
        ttl=600,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
    )
    await executor.execute("cached")
    with pytest.raises(DiscoveryError):
        await executor.execute("first")
    now[0] = 20
    with pytest.raises(DiscoveryError) as raised:
        await executor.execute("different")
    assert raised.value.retry_after_seconds == 280
    assert await executor.execute("cached") == {"elements": []}
    assert len(calls) == 2
    now[0] = 301
    with pytest.raises(DiscoveryError):
        await executor.execute("after cooldown")
    assert len(calls) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("recovers", [True, False])
async def test_overpass_retries_html_duplicate_once(recovers):
    responses = [
        b"<html>Dispatcher_Client::request_read_and_idx::duplicate_query</html>"
    ]
    responses.append(b'{"elements":[]}' if recovers else responses[0])
    requests, delays = [], []

    def handler(request):
        requests.append(request.content)
        return httpx.Response(200, content=responses.pop(0))

    async def sleep(delay):
        delays.append(delay)

    executor = OverpassExecutor(
        sleep=sleep,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
    )
    if recovers:
        assert await executor.execute("original query") == {"elements": []}
        assert await executor.execute("original query") == {"elements": []}
    else:
        with pytest.raises(DiscoveryError) as raised:
            await executor.execute("original query")
        assert raised.value.code == "duplicate_query"
        assert raised.value.retryable
        assert raised.value.retry_after_seconds == 26
        assert not executor.cache
    assert delays == [26]
    assert len(requests) == 2 and requests[0] == requests[1]


@pytest.mark.asyncio
async def test_overpass_non_json_is_an_upstream_error():
    executor = OverpassExecutor(
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, content=b"<html>Unavailable</html>")
            )
        ),
    )
    with pytest.raises(DiscoveryError) as raised:
        await executor.execute("query")
    assert raised.value.code == "invalid_upstream_response"
    assert raised.value.retryable
    assert not executor.cache


@pytest.mark.asyncio
async def test_nominatim_serializes_caches_and_respects_cooldown():
    now, starts = [0.0], []

    async def sleep(delay):
        now[0] += delay

    def handler(request):
        starts.append(now[0])
        assert "authorization" not in request.headers
        if request.url.params["q"] == "busy":
            return httpx.Response(429, headers={"Retry-After": "120"})
        return httpx.Response(200, json=[])

    executor = NominatimExecutor(
        clock=lambda: now[0],
        sleep=sleep,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
    )
    await asyncio.gather(*(executor.search({"q": str(i)}) for i in range(3)))
    assert starts == [0, 1, 2]
    assert await executor.search({"q": "0"}) == []
    with pytest.raises(DiscoveryError):
        await executor.search({"q": "busy"})
    with pytest.raises(DiscoveryError) as raised:
        await executor.search({"q": "other"})
    assert raised.value.retry_after_seconds == 120
    assert len(starts) == 4


@pytest.mark.asyncio
async def test_preferences_do_not_turn_missing_tags_into_negative_facts(monkeypatch):
    mock = AsyncMock(
        return_value={
            "elements": [
                {
                    "type": "node",
                    "id": 1,
                    "lat": 40.18,
                    "lon": 44.51,
                    "tags": {
                        "amenity": "cafe",
                        "name": "Local",
                        "opening_hours": "24/7",
                    },
                },
                {
                    "type": "node",
                    "id": 2,
                    "lat": 40.181,
                    "lon": 44.51,
                    "tags": {
                        "amenity": "cafe",
                        "name": "Other",
                        "name:ru": "Кафе",
                        "internet_access": "wlan",
                        "opening_hours": "24/7",
                    },
                },
                {
                    "type": "node",
                    "id": 3,
                    "lat": 40.18,
                    "lon": 44.51,
                    "tags": {"amenity": "cafe", "opening_hours": "24/7 off"},
                },
            ]
        }
    )
    monkeypatch.setattr(read_tools, "execute_overpass", mock)
    response = await read_tools.search_nearby_places(
        40.18,
        44.51,
        categories=["cafe"],
        preferred_tags={"internet_access": "wlan"},
        language="ru",
        open_now=True,
        at_time="2026-09-08T12:00:00+04:00",
    )
    data = response["data"]
    assert [p["id"] for p in data["places"]] == [2, 1]
    preferred, unknown = data["places"]
    assert preferred["name"] == "Кафе"
    assert preferred["matched_reasons"] == ["internet_access=wlan"]
    assert "internet_access" in unknown["unknown_features"]
    assert data["candidates_total"] == 3 and data["total"] == 2
    assert data["evaluated_at"] == "2026-09-08T12:00:00+04:00"
    assert (
        "internet_access" not in mock.await_args.args[0]
    )  # Preference is not a hard filter.


@pytest.mark.parametrize(
    "hours,expected",
    [
        (None, "unknown"),
        ("invalid hours", "unknown"),
        ("24/7", "open"),
        ("24/7 off", "closed"),
        ("Mo-Fr 10:00-18:00", "open"),
        ("Mo-Fr 10:00-18:00; Tu off", "closed"),
    ],
)
def test_opening_hours_uses_place_timezone_and_exceptions(hours, expected):
    # Tuesday 07:00 UTC is 11:00 at these coordinates, independent of server TZ.
    assert (
        opening_state(
            hours,
            {"lat": 40.18, "lon": 44.51},
            datetime(2026, 9, 8, 7, tzinfo=timezone.utc),
        )
        == expected
    )


@pytest.mark.asyncio
async def test_details_preserve_public_source_even_when_edits_use_development(
    monkeypatch,
):
    monkeypatch.setattr(read_tools.config, "osm_use_dev_api", True)
    query = AsyncMock(
        return_value={
            "elements": [
                {
                    "type": "way",
                    "id": 17,
                    "center": {"lat": 40.18, "lon": 44.51},
                    "tags": {"leisure": "park"},
                }
            ]
        }
    )
    monkeypatch.setattr(read_tools, "execute_overpass", query)
    response = await read_tools.get_place_details("osm:way:17")
    assert response["success"]
    assert response["data"]["place"]["place_ref"] == "osm:way:17"
    assert response["data"]["place"]["source"] == "openstreetmap"
    assert response["data"]["place"]["distance_meters"] is None
    assert "way(17)" in query.await_args.args[0]


@pytest.mark.asyncio
async def test_geocoder_preserves_ambiguity_order_and_real_errors(monkeypatch):
    source = [
        {
            "lat": "40.18",
            "lon": "44.51",
            "osm_type": "node",
            "osm_id": i,
            "display_name": str(i),
            "category": "place",
            "type": "city",
            "importance": importance,
        }
        for i, importance in [(1, 0.1), (2, 0.9)]
    ]
    mock = AsyncMock(return_value=source)
    monkeypatch.setattr(read_tools._nominatim, "search", mock)
    resolved = await read_tools.resolve_location(
        "Город", language="ru", countrycodes=["AM"]
    )
    assert resolved["data"]["ambiguous"]
    assert [p["display_name"] for p in resolved["data"]["candidates"]] == ["1", "2"]
    assert mock.await_args.args[0]["format"] == "jsonv2"
    assert mock.await_args.args[0]["countrycodes"] == "am"
    old = await read_tools.smart_geocode("Город")
    assert old["data"]["best_match"]["display_name"] == "1"
    assert old["data"]["best_match"]["class"] == "place"
    assert "confidence" not in old["data"]["best_match"]
    mock.side_effect = DiscoveryError(
        "busy", "rate_limited", retryable=True, retry_after_seconds=60
    )
    failed = await read_tools.smart_geocode("Город")
    assert not failed["success"]
    assert failed["error_details"]["retry_after_seconds"] == 60
    mock.side_effect = None
    mock.return_value = []
    empty = await read_tools.resolve_location("Город")
    assert empty["success"] and empty["data"]["count"] == 0


@pytest.mark.asyncio
async def test_mcp_error_has_structured_retry_information(monkeypatch):
    from src.osm_edit_mcp.server import mcp

    monkeypatch.setattr(
        read_tools,
        "execute_overpass",
        AsyncMock(
            side_effect=DiscoveryError(
                "busy", "rate_limited", retryable=True, retry_after_seconds=120
            )
        ),
    )
    result = await mcp.call_tool(
        "search_nearby_places", {"lat": 0, "lon": 0, "categories": ["cafe"]}
    )
    assert result.isError
    assert result.structuredContent["error_details"]["code"] == "rate_limited"
    assert result.structuredContent["error_details"]["retry_after_seconds"] == 120


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw", [b"not JSON", b"{}", b"[null]", b'[{"lat":"nan","lon":1}]']
)
async def test_bad_geocoding_payload_is_not_an_argument_error_or_cached(
    monkeypatch, raw
):
    executor = NominatimExecutor(
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=raw)
            )
        )
    )
    monkeypatch.setattr(read_tools, "_nominatim", executor)
    response = await read_tools.resolve_location("Town")
    assert not response["success"]
    assert response["error_details"]["code"] == "invalid_upstream_response"
    assert response["error_details"]["retryable"] and response["next_steps"]
    assert not executor.cache


@pytest.mark.asyncio
async def test_reverse_and_forward_share_config_rate_limit_and_cache(monkeypatch):
    now, calls = [0.0], []

    async def delay(seconds):
        now[0] += seconds

    def provider(request):
        assert (
            request.url.host == "places.example"
            and "authorization" not in request.headers
        )
        calls.append((request.url.path, now[0]))
        if request.url.path == "/v1/search":
            return httpx.Response(200, json=[])
        if request.url.params["lat"] == "3":
            return httpx.Response(503, headers={"Retry-After": "120"})
        return httpx.Response(
            200, json={"display_name": "Square", "address": {"town": "Example"}}
        )

    monkeypatch.setattr(
        read_tools.config, "osm_nominatim_url", "https://places.example/v1/"
    )
    executor = NominatimExecutor(
        clock=lambda: now[0],
        sleep=delay,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(provider)
        ),
    )
    monkeypatch.setattr(read_tools, "_nominatim", executor)
    local = await read_tools.validate_coordinates(1, 2, reverse_geocode=False)
    assert local["data"]["is_valid"] and "location_info" not in local["data"]
    assert not (await read_tools.validate_coordinates(99, 2))["data"]["is_valid"]
    assert not calls
    await read_tools.resolve_location("Example")
    for _ in range(2):
        result = await read_tools.validate_coordinates(1, 2)
        assert result["data"]["location_info"]["display_name"] == "Square"
    busy = await read_tools.validate_coordinates(3, 4)
    assert busy["success"] and busy["data"]["is_valid"]
    assert busy["data"]["location_error"]["error_details"]["retry_after_seconds"] == 120
    assert (await read_tools.resolve_location("Other"))["error_details"][
        "code"
    ] == "rate_limited"
    assert calls == [("/v1/search", 0), ("/v1/reverse", 1), ("/v1/reverse", 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("budget", "requested"), [(35, 45), (5, 15)])
async def test_duplicate_query_honors_retry_after_across_requests(budget, requested):
    calls = []

    def provider(request):
        calls.append(request.content)
        return httpx.Response(
            200, content=b"::duplicate_query", headers={"Retry-After": str(requested)}
        )

    executor = OverpassExecutor(
        total_timeout=budget,
        clock=lambda: 0.0,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(provider)
        ),
    )
    with pytest.raises(DiscoveryError) as error:
        await executor.execute("first")
    assert error.value.code == "duplicate_query"
    assert error.value.retry_after_seconds == max(26, requested)
    with pytest.raises(DiscoveryError) as error:
        await executor.execute("next")
    assert (
        error.value.code == "rate_limited"
        and error.value.retry_after_seconds == requested
    )
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_overpass_does_not_sleep_past_deadline_or_cache_broken_elements():
    responses = [
        httpx.Response(200, json={"elements": [None]}),
        httpx.Response(429, headers={"Retry-After": "10"}),
    ]
    no_sleep = AsyncMock()
    executor = OverpassExecutor(
        total_timeout=2,
        sleep=no_sleep,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: responses.pop(0))
        ),
    )
    for expected in ("invalid_upstream_response", "rate_limited"):
        with pytest.raises(DiscoveryError) as error:
            await executor.execute("test")
        assert error.value.code == expected
    no_sleep.assert_not_awaited()
    assert not executor.cache


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "element",
    [
        {},
        {"type": "node"},
        {"type": "node", "id": True},
        {"type": "way", "id": -7},
        {"type": "other", "id": 42},
        {"type": "node", "id": 42, "tags": []},
        {"type": "node", "id": 42, "tags": {"name": None}},
        {"type": "way", "id": 42, "center": "invalid"},
    ],
)
async def test_malformed_overpass_element_cannot_hide_a_place(monkeypatch, element):
    answers = [
        {"elements": [element]},
        {"elements": [{"type": "node", "id": 42, "lat": 1, "lon": 2}]},
    ]

    def handler(request):
        return httpx.Response(200, json=answers.pop(0))

    executor = OverpassExecutor(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setattr(read_tools, "execute_overpass", executor.execute)
    failure = await read_tools.get_place_details("osm:node:42")
    assert not failure["success"]
    assert failure["error_details"]["code"] == "invalid_upstream_response"
    assert failure["error_details"]["retryable"] and not executor.cache
    retry = await read_tools.get_place_details("osm:node:42")
    assert retry["success"] and not answers
    assert (await read_tools.get_place_details("osm:node:42"))["success"]
