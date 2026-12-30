import xml.etree.ElementTree as ET

import pytest

from src.osm_edit_mcp import read_tools


class Response:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class Client:
    def __init__(self, response):
        self.response = response
        self.urls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, url):
        self.urls.append(url)
        return self.response


@pytest.mark.asyncio
async def test_get_osm_way_uses_public_client(monkeypatch):
    client = Client(
        Response(
            '<osm><way id="1550120134" version="1">'
            '<nd ref="1"/><nd ref="2"/>'
            '<tag k="highway" v="residential"/></way></osm>'
        )
    )
    monkeypatch.setattr(read_tools, "get_public_client", lambda: client)

    result = await read_tools.get_osm_way(1550120134)

    assert result["success"] is True
    assert result["data"]["elements"][0]["id"] == 1550120134
    assert result["data"]["elements"][0]["tags"] == {"highway": "residential"}
    assert client.urls == [f"{read_tools.config.current_api_base_url}/way/1550120134"]


@pytest.mark.asyncio
async def test_get_changeset_returns_changeset_data(monkeypatch):
    client = Client(
        Response(
            '<osm><changeset id="187530272" open="false" changes_count="16" '
            'comments_count="0" user="sky-is-here" uid="23063276" '
            'min_lat="41.758" min_lon="41.762" max_lat="41.759" '
            'max_lon="41.764">'
            '<tag k="comment" v="Add surveyed residential road"/>'
            "</changeset></osm>"
        )
    )
    monkeypatch.setattr(read_tools, "get_public_client", lambda: client)

    result = await read_tools.get_changeset(187530272)

    assert result["success"] is True
    changeset = result["data"]["elements"][0]
    assert changeset["id"] == 187530272
    assert changeset["open"] is False
    assert changeset["changes_count"] == 16
    assert changeset["tags"]["comment"] == "Add surveyed residential road"


@pytest.mark.asyncio
async def test_get_changeset_history_uses_shared_config_and_client(monkeypatch):
    client = Client(
        Response(
            '<osm><changeset id="187530272" open="false" changes_count="16" '
            'user="sky-is-here" uid="23063276">'
            '<tag k="comment" v="Add surveyed residential road"/>'
            "</changeset></osm>"
        )
    )
    monkeypatch.setattr(read_tools, "get_public_client", lambda: client)

    result = await read_tools.get_changeset_history(user_id=23063276, limit=5)

    assert result["success"] is True
    assert result["data"]["changesets"][0]["id"] == 187530272
    assert result["data"]["changesets"][0]["tags"]["comment"] == (
        "Add surveyed residential road"
    )
    assert client.urls == [
        f"{read_tools.config.current_api_base_url}/changesets?limit=5&user=23063276"
    ]


@pytest.mark.asyncio
async def test_export_osm_xml_escapes_tags(monkeypatch):
    async def fake_area(_bbox):
        return {
            "success": True,
            "data": {
                "elements": [
                    {
                        "type": "node",
                        "id": 1,
                        "lat": 41.0,
                        "lon": 42.0,
                        "tags": {"name": 'A&B "Road"'},
                    }
                ]
            },
        }

    monkeypatch.setattr(read_tools, "get_osm_elements_in_area", fake_area)

    result = await read_tools.export_osm_data("41,42,43,44", format="xml")

    assert result["success"] is True
    root = ET.fromstring(result["data"]["exported_data"])
    assert root.find(".//tag").get("v") == 'A&B "Road"'


@pytest.mark.asyncio
async def test_natural_language_parser_never_suggests_unregistered_writes():
    result = await read_tools.parse_natural_language_osm_request(
        "Add a cafe named Survey Stop"
    )

    assert result["success"] is True
    suggestions = result["data"]["action_suggestions"]
    assert "not supported" in suggestions["delete"]
    assert "safe profile" in suggestions["create"]
    assert "safe profile" in suggestions["update"]
    assert "create_place_from_description" not in str(suggestions)
    assert "find_and_update_place" not in str(suggestions)
    assert "delete_place_from_description" not in str(suggestions)


@pytest.mark.asyncio
async def test_area_export_preserves_members_and_reports_incomplete_geometry(
    monkeypatch,
):
    from datetime import datetime, timezone

    elements = [
        {"type": "node", "id": 1, "lat": 0, "lon": 0, "uid": 42},
        {"type": "node", "id": 2, "lat": 0, "lon": 1},
        {"type": "node", "id": 3, "lat": 1, "lon": 1},
        {"type": "way", "id": 10, "nodes": [1, 2, 3], "version": 2},
        {"type": "way", "id": 11, "nodes": [1, 3]},
        {
            "type": "relation",
            "id": 20,
            "tags": {"type": "multipolygon"},
            "members": [
                {"type": "way", "ref": 11, "role": "outer"},
                {"type": "way", "ref": 10, "role": "outer"},
            ],
        },
        {
            "type": "relation",
            "id": 21,
            "tags": {"type": "route"},
            "members": [
                {"type": "node", "ref": 1, "role": "platform"},
                {"type": "way", "ref": 10, "role": ""},
                {"type": "way", "ref": 999, "role": ""},
            ],
        },
    ]

    async def fake_area(_bbox):
        return {"success": True, "data": {"elements": elements}}

    monkeypatch.setattr(read_tools, "get_osm_elements_in_area", fake_area)
    bbox = "0,0,1,1"
    geojson = (await read_tools.export_osm_data(bbox, "geojson"))["data"]
    features = geojson["exported_data"]["features"]
    assert geojson["element_count"] == len(features) == len(elements)
    assert geojson["incomplete_geometry_count"] == 1
    assert features[3]["geometry"] == {
        "type": "LineString",
        "coordinates": [[0, 0], [1, 0], [1, 1]],
    }
    assert features[5]["geometry"]["type"] == "Polygon"
    assert features[6]["geometry"]["type"] == "GeometryCollection"
    assert features[6]["properties"]["members"] == elements[6]["members"]
    assert features[6]["properties"]["geometry_complete"] is False

    xml = (await read_tools.export_osm_data(bbox, "xml"))["data"]["exported_data"]
    root = ET.fromstring(xml)
    assert root.find("./node").get("uid") == "42"
    assert root.find("./way").get("version") == "2"
    assert [nd.get("ref") for nd in root.findall("./way[@id='10']/nd")] == [
        "1",
        "2",
        "3",
    ]
    assert root.find("./relation[@id='21']/member").get("role") == "platform"

    before = datetime.now(timezone.utc)
    raw = (await read_tools.export_osm_data(bbox, "json", False))["data"][
        "exported_data"
    ]
    assert (
        before
        <= datetime.fromisoformat(raw["export_timestamp"])
        <= datetime.now(timezone.utc)
    )
    assert "uid" not in raw["elements"][0]
    assert "uid" in elements[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "xml",
    [
        "private upstream body",
        "<html>private upstream body</html>",
        "<osm><node id='1' lat='0'/></osm>",
        "<osm><error>private upstream body</error></osm>",
        "<osm><way id='1'><nd/></way></osm>",
        "<osm><node id='1' lat='nan' lon='13'/></osm>",
        "<osm><relation id='private upstream body'/></osm>",
    ],
)
async def test_invalid_area_never_becomes_an_empty_success(monkeypatch, xml):
    client = Client(Response(xml))
    monkeypatch.setattr(read_tools, "get_public_client", lambda: client)
    for tool in (
        read_tools.get_osm_elements_in_area,
        read_tools.export_osm_data,
        read_tools.get_osm_statistics,
    ):
        failed = await tool("1,1,1.1,1.1")
        assert not failed["success"] and "data" not in failed
        assert failed["error_details"]["code"] == "invalid_upstream_response"
        assert failed["error_details"]["retryable"]
        assert "private upstream body" not in str(failed)


@pytest.mark.asyncio
async def test_read_requires_expected_element_and_redacts_history_errors(monkeypatch):
    client = Client(Response("<osm><way id='5'/></osm>"))
    monkeypatch.setattr(read_tools, "get_public_client", lambda: client)
    for tool in (
        read_tools.get_osm_node,
        read_tools.get_osm_way,
        read_tools.get_osm_relation,
        read_tools.get_changeset,
    ):
        result = await tool(3)
        assert (
            not result["success"]
            and result["error_details"]["code"] == "invalid_upstream_response"
        )
    client.response = Response("private upstream body")
    history = await read_tools.get_changeset_history()
    assert not history["success"] and "private upstream body" not in str(history)


@pytest.mark.asyncio
async def test_invalid_bbox_is_a_local_error(monkeypatch):
    monkeypatch.setattr(
        read_tools, "get_public_client", lambda: pytest.fail("unexpected call")
    )
    for value in ("oops", "1,1,2,1", "-190,1,1,2", "1,1,1.2,2&x=foo"):
        result = await read_tools.get_osm_elements_in_area(value)
        assert result["error_details"]["code"] == "invalid_arguments"
        assert not result["error_details"]["retryable"]


@pytest.mark.asyncio
async def test_tag_frequency_counts_elements_instead_of_distinct_values(monkeypatch):
    xml = (
        "<osm>"
        + "".join(
            f"<way id='{i}'><tag k='highway' v='residential'/></way>"
            for i in range(1, 101)
        )
        + "</osm>"
    )
    monkeypatch.setattr(read_tools, "get_public_client", lambda: Client(Response(xml)))
    stats = await read_tools.get_osm_statistics("1,1,1.1,1.1")
    assert stats["data"]["tag_frequency"] == {"highway": 100}
    assert not stats["data"]["data_quality"]["duplicate_check_performed"]


@pytest.mark.parametrize(
    "tags,expected",
    [
        ({"leisure": "pitch"}, "Polygon"),
        ({"leisure": "pitch", "area": "no"}, "LineString"),
        ({"highway": "track"}, "LineString"),
    ],
)
def test_geojson_preserves_surveyed_pitch_and_explicit_area_policy(tags, expected):
    from src.osm_edit_mcp.area_export import export_geojson

    elements = [
        {"type": "node", "id": i, "lat": lat, "lon": lon}
        for i, (lat, lon) in enumerate([(1, 2), (1, 3), (2, 3), (2, 2)], 1)
    ]
    elements.append({"type": "way", "id": 7, "nodes": [1, 2, 3, 4, 1], "tags": tags})
    area = export_geojson(elements, False)["features"][-1]
    assert area["geometry"]["type"] == expected
    elements[-1]["nodes"] = [1, 2, 3, 4]
    open_way = export_geojson(elements, False)["features"][-1]
    assert open_way["geometry"]["type"] == "LineString"
