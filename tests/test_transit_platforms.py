"""Typed platform geometry and stop_area review through the public tool workflow."""

import xml.etree.ElementTree as ET
from unittest.mock import AsyncMock

import httpx
import pytest

from src.osm_edit_mcp import (
    edit_tools,
    track_tools,
    transit_apply,
    transit_corridor,
    transit_stop_area,
    transit_tools,
)
from src.osm_edit_mcp.proposal_store import ProposalStore
from src.osm_edit_mcp.transit_platforms import StopRef
from tests.test_transit_apply import Confirmation
from tests.test_transit_tools import SurveyOSM

AREA = """<relation id="91" version="2">
  <member type="node" ref="201" role="platform"/>
  <member type="way" ref="201" role="platform"/>
  <member type="node" ref="301" role="entrance"/>
  <tag k="type" v="public_transport"/><tag k="public_transport" v="stop_area"/>
  <tag k="name:tg" v="Истгоҳ"/>
</relation>"""


class PlatformOSM(SurveyOSM):
    def __init__(self):
        super().__init__()
        self.versions.update({301: 1, 302: 1, 303: 1, 304: 1, 305: 1, 306: 1})
        self.area = None
        self.after = None
        self.route = None
        self.platform_relation = ET.fromstring(
            '<relation id="93" version="3"><member type="way" ref="202" role="outer"/>'
            '<tag k="type" v="multipolygon"/><tag k="public_transport" v="platform"/>'
            '<tag k="bus" v="yes"/></relation>'
        )
        self.platform_ways = {
            201: ET.fromstring(
                '<way id="201" version="2"><nd ref="301"/><nd ref="302"/>'
                '<tag k="public_transport" v="platform"/><tag k="bus" v="yes"/></way>'
            ),
            202: ET.fromstring(
                '<way id="202" version="1"><nd ref="303"/><nd ref="304"/>'
                '<nd ref="305"/><nd ref="306"/><nd ref="303"/>'
                '<tag k="highway" v="platform"/><tag k="area" v="yes"/></way>'
            ),
        }

    def nodes_xml(self, ids):
        extra = {
            301: (37.99995, 67.99998),
            302: (37.99995, 68.00002),
            303: (37.99992, 68.00198),
            304: (37.99995, 68.00198),
            305: (37.99995, 68.00202),
            306: (37.99992, 68.00202),
        }
        root = super().nodes_xml([ref for ref in ids if ref not in extra])
        for ref in set(ids) & extra.keys():
            lat, lon = extra[ref]
            ET.SubElement(
                root,
                "node",
                id=str(ref),
                version=str(self.versions[ref]),
                lat=str(lat),
                lon=str(lon),
            )
        return root

    async def respond(self, req):
        path = req.url.path
        if path.endswith("/ways"):
            root = ET.Element("osm")
            root.extend(
                self.way_xml() if i == "7" else self.platform_ways[int(i)]
                for i in req.url.params["ways"].split(",")
            )
            return httpx.Response(200, content=ET.tostring(root))
        if path.endswith("/map"):
            root = self.nodes_xml(self.versions.keys() - {7})
            root.extend([*self.platform_ways.values(), self.platform_relation])
            if self.area is not None:
                root.append(self.area)
            return httpx.Response(200, content=ET.tostring(root))
        if path.endswith("/relations") and "relations" in req.url.params:
            assert req.url.params["relations"] == "93"
            return self.xml("osm", self.platform_relation)
        if path.endswith("/relations") and self.area is not None:
            return self.xml("osm", self.area)
        if path.endswith("/relation/51") and self.route is not None:
            return self.xml("osm", self.route)
        if path.endswith("/relation/91") and self.area is not None:
            return self.xml("osm", self.area)
        if path.endswith("/relation/33/1") and self.created is not None:
            return self.xml("osm", self.created)
        if path.endswith("/relation/91/3") and self.after is not None:
            return self.xml("osm", self.after)
        if path.endswith("/77/upload") and self.area is not None:
            self.requests.append(req)
            change = ET.fromstring(req.content)
            assert [op.tag for op in change] == ["modify"]
            self.after = change[0][0]
            assert self.after.attrib == {"id": "91", "version": "2", "changeset": "77"}
            self.after.attrib.update(version="3", uid=str(self.uid))
            return httpx.Response(
                200,
                text='<diffResult><relation old_id="91" new_id="91" new_version="3"/></diffResult>',
            )
        return await super().respond(req)


@pytest.fixture
def api(tmp_path, monkeypatch):
    api = PlatformOSM()
    store = ProposalStore(tmp_path / "proposals.sqlite")
    monkeypatch.setattr(track_tools, "_PROPOSAL_STORE", store)
    monkeypatch.setattr(edit_tools, "_PROPOSAL_STORE", store)
    monkeypatch.setattr(track_tools, "_PROPOSALS", {})
    for module in (transit_tools, transit_apply, transit_stop_area):
        monkeypatch.setattr(module, "get_public_client", api.attach_client)
        monkeypatch.setattr(module, "get_authenticated_client", api.attach_client)
        monkeypatch.setattr(
            module,
            "verify_write_identity",
            AsyncMock(return_value={"user_id": api.uid}),
        )
    monkeypatch.setattr(transit_corridor, "get_public_client", api.attach_client)
    return api


async def apply(data):
    return await track_tools.apply_osm_edit(
        data["proposal_id"],
        data["proposal_digest"],
        Confirmation(data["proposal_digest"]),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "last", [StopRef(type="way", ref=202), StopRef(type="relation", ref=93)]
)
async def test_platforms_discovery_and_verified_route_upload(api, last):
    points = [transit_tools.SurveyStop(lat=37.99995, lon=lon) for lon in (68.0, 68.002)]
    found = (await transit_tools.find_bus_route_stops(points))["data"]["stops"]
    first = {(c["type"], c["id"]) for c in found[0]["candidates"]}
    assert {("node", 201), ("way", 201)} <= first
    assert {("way", 202), ("relation", 93)} <= {
        (c["type"], c["id"]) for c in found[1]["candidates"]
    }
    preview = await transit_tools.preview_bus_route(
        "1",
        "A",
        "B",
        [7],
        source="Survey",
        source_basis="survey",
        prepare_upload=True,
        stop_members=[StopRef(type="way", ref=201), last],
    )
    assert preview["success"], preview
    data = preview["data"]
    assert [m["role"] for m in data["members"]] == ["platform", "platform", ""]
    assert {
        f["geometry"]["type"]
        for f in data["proposed_geojson"]["features"]
        if f["properties"].get("feature") == "platform_geometry"
    } == {"LineString", "Polygon"}
    assert not api.only_writes()
    result = await apply(data)
    assert result["success"], result
    assert api.created.findall("member")[1].get("type") == last.type
    assert (await edit_tools.verify_osm_edit(data["proposal_id"]))["success"]


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["boundary_node", "boundary_way"])
async def test_changed_polygon_dependency_blocks_publish(api, changed):
    preview = await transit_tools.preview_bus_route(
        "1",
        "A",
        "B",
        [7],
        source="Survey",
        source_basis="survey",
        prepare_upload=True,
        stop_members=[StopRef(type="way", ref=201), StopRef(type="relation", ref=93)],
    )
    assert preview["success"], preview
    if changed == "boundary_node":
        api.versions[303] += 1
    else:
        api.platform_ways[202].set("version", "2")
    result = await apply(preview["data"])
    assert not result["success"] and "geometry changed" in result["error"]
    assert not api.only_writes()


@pytest.mark.asyncio
async def test_stop_area_discovery_update_and_duplicate_protection(api):
    api.area = ET.fromstring(AREA)
    point = transit_tools.SurveyStop(lat=37.99995, lon=68.0)
    matches = (await transit_tools.find_bus_route_stops([point]))["data"]["stops"][0][
        "candidates"
    ]
    assert {m["type"] for m in matches if m["stop_area_ids"] == [91]} == {"node", "way"}
    selected = [StopRef(type="node", ref=201), StopRef(type="way", ref=201)]
    duplicate = await transit_stop_area.preview_bus_stop_area(
        "Survey",
        stop_members=selected,
        source_basis="survey",
        prepare_upload=True,
    )
    assert not duplicate["success"] and duplicate["data"]["existing_stop_area_ids"] == [
        91
    ]
    preview = await transit_stop_area.preview_bus_stop_area(
        "Survey",
        relation_id=91,
        tag_changes={"name": "A"},
        source_basis="survey",
        prepare_upload=True,
    )
    assert preview["success"], preview
    data = preview["data"]
    assert data["changes"]["members"] == []
    assert data["relation_tags"]["name:tg"] == "Истгоҳ"
    assert [m["role"] for m in data["members"]] == ["platform", "platform", "entrance"]
    applied = await apply(data)
    assert applied["success"], applied
    assert applied["data"]["relation_id"] == 91
    assert (await edit_tools.verify_osm_edit(data["proposal_id"]))["success"]


@pytest.mark.asyncio
async def test_stop_area_create_and_typed_corridor_exclusion(api):
    points = [
        transit_corridor.SurveyPoint(lat=38.0, lon=lon)
        for lon in (68.0, 68.001, 68.002)
    ]
    selected = [StopRef(type="node", ref=201), StopRef(type="way", ref=201)]
    result = await transit_corridor.suggest_bus_route_stops(
        points=points,
        provider="editing_api",
        excluded_stop_members=[selected[1]],
    )
    assert result["success"], result
    data = result["data"]
    assert [s["stop_member"] for s in data["excluded"]] == [{"type": "way", "ref": 201}]
    assert any(s.get("node_id") == 201 for s in data["candidates"])
    preview = await transit_stop_area.preview_bus_stop_area(
        "Survey",
        stop_members=selected,
        source_basis="survey",
        prepare_upload=True,
    )
    assert preview["success"], preview
    applied = await apply(preview["data"])
    assert applied["success"], applied
    assert api.created.find("tag[@k='public_transport']").get("v") == "stop_area"


@pytest.mark.asyncio
async def test_route_update_preserves_typed_platform_roles_and_road_order(api):
    api.route = ET.fromstring(
        '<relation id="51" version="7"><member type="way" ref="201" role="platform_entry_only"/>'
        '<member type="relation" ref="93" role="platform_exit_only"/>'
        '<member type="way" ref="7" role=""/>'
        '<tag k="type" v="route"/><tag k="route" v="bus"/><tag k="public_transport:version" v="2"/>'
        '<tag k="ref" v="1"/><tag k="from" v="A"/><tag k="to" v="B"/></relation>'
    )
    result = await transit_tools.preview_bus_route_update(
        51, "Field survey", tag_changes={"operator": "City"}, source_basis="survey"
    )
    assert result["success"], result
    data = result["data"]
    assert data["changes"]["members"] == []
    assert [(m["type"], m["ref"], m["role"]) for m in data["members"]] == [
        ("way", 201, "platform_entry_only"),
        ("relation", 93, "platform_exit_only"),
        ("way", 7, ""),
    ]
    assert [r["way_id"] for r in data["traversals"]] == [7]
