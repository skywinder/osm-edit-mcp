import asyncio
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import httpx
import pytest

from src.osm_edit_mcp import edit_tools, track_tools, write_tools
from src.osm_edit_mcp.proposal_store import ProposalStore

SIMPLE_GPX = """<?xml version="1.0"?>
<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>Survey road</name><trkseg>
    <trkpt lat="41.0000" lon="44.0000"><time>2026-01-01T00:00:00Z</time></trkpt>
    <trkpt lat="41.0000" lon="44.0000"/>
    <trkpt lat="41.0001" lon="44.0001"><time>2026-01-01T00:01:00Z</time></trkpt>
    <trkpt lat="41.0002" lon="44.0002"><time>2026-01-01T00:02:00Z</time></trkpt>
  </trkseg></trk>
</gpx>"""


@pytest.fixture(autouse=True)
def verified_osm_identity(monkeypatch):
    async def verify(client):
        return {
            "user_id": 123,
            "username": "test-mapper",
            "permissions": ["write_api"],
        }

    monkeypatch.setattr(track_tools, "verify_write_identity", verify)


class FakeResponse:
    def __init__(self, status_code=200, text="", payload=None):
        self.status_code = status_code
        self.text = text
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeClient:
    def __init__(self, get_responses=None, post_response=None):
        self.get_responses = get_responses or {}
        self.post_response = post_response
        self.posts = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, url):
        for suffix, response in self.get_responses.items():
            if url.endswith(suffix):
                return response
        return FakeResponse(404, "not found")

    async def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return self.post_response or FakeResponse(500, "missing fake response")


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ReadTimeout])
async def test_unavailable_valhalla_returns_actionable_optional_failure(
    monkeypatch, error_type
):
    async def offline(*args, **kwargs):
        raise error_type("synthetic unavailable service")

    monkeypatch.setattr(
        track_tools,
        "_resolve_track_selection",
        lambda _: SimpleNamespace(points=[(1, 2), (1.1, 2.1)]),
    )
    monkeypatch.setattr(track_tools, "valhalla_match_track", offline)
    result = await track_tools.match_track_selection("test-selection")
    assert result["success"] is False
    assert result["error"] == error_type.__name__
    assert result["optional"] is True
    assert "OSM_VALHALLA_URL" in str(result["next_steps"])
    assert "suggest_track_road_candidates" in str(result["next_steps"])


@pytest.mark.asyncio
async def test_preview_without_identity_explains_auth_and_never_builds_proposal(
    monkeypatch,
):
    async def unauthenticated(client):
        raise PermissionError("Authentication required")

    async def forbidden_preview(*args, **kwargs):
        pytest.fail("A proposal must not be built without verified identity")

    client = FakeClient()
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: client)
    monkeypatch.setattr(track_tools, "verify_write_identity", unauthenticated)
    monkeypatch.setattr(track_tools, "_preview_create", forbidden_preview)
    result = await track_tools.preview_track_road_edit(
        action="create",
        changeset_comment="Synthetic test",
        changeset_source="survey",
        gpx_xml=SIMPLE_GPX,
        segment_id="trk-0-seg-0",
        tags={"highway": "service"},
    )
    assert result["success"] is False
    assert result["authentication_required"] is True
    assert "write_api" in result["message"]
    assert "preview_uri" in str(result["next_steps"])
    assert client.posts == []


class MapClient:
    def __init__(self, xml):
        self.xml = xml
        self.urls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, url, **kwargs):
        self.urls.append((url, kwargs))
        return FakeResponse(text=self.xml)


class AcceptingContext:
    def __init__(self, proposal_digest):
        self.proposal_digest = proposal_digest
        self.message = None

    async def elicit(self, message, schema):
        self.message = message
        return SimpleNamespace(
            action="accept",
            data=track_tools.ApplyConfirmation(
                confirm=True,
                proposal_digest=self.proposal_digest,
            ),
        )


def capabilities_xml(waynodes=2000, changes=10000):
    return (
        '<osm><api><waynodes maximum="%s"/>'
        '<changesets maximum_elements="%s"/></api></osm>' % (waynodes, changes)
    )


def make_way(way_id, node_ids, coordinates, tags=None, version=3):
    nodes = {
        node_id: {
            "id": node_id,
            "lat": point[0],
            "lon": point[1],
            "version": 1,
            "tags": {},
        }
        for node_id, point in zip(node_ids, coordinates)
    }
    return {
        "id": way_id,
        "version": version,
        "node_ids": list(node_ids),
        "nodes": nodes,
        "tags": tags or {"highway": "residential"},
    }


@pytest.mark.asyncio
async def test_analyze_gpx_is_namespace_tolerant_and_deduplicates_points():
    result = await track_tools.analyze_gpx_track(gpx_xml=SIMPLE_GPX)

    assert result["success"] is True
    segment = result["data"]["segments"][0]
    assert segment["segment_id"] == "trk-0-seg-0"
    assert segment["point_count"] == 3
    assert segment["start_time"] == "2026-01-01T00:00:00Z"
    assert segment["end_time"] == "2026-01-01T00:02:00Z"


@pytest.mark.asyncio
async def test_analyze_requires_exactly_one_source():
    missing = await track_tools.analyze_gpx_track()
    both = await track_tools.analyze_gpx_track(gpx_xml=SIMPLE_GPX, gpx_path="track.gpx")

    assert missing["success"] is False
    assert both["success"] is False
    assert "exactly one" in missing["detail"]


@pytest.mark.asyncio
async def test_track_selection_crops_by_indexes_and_preserves_requested_direction():
    analysis = await track_tools.analyze_gpx_track(gpx_xml=SIMPLE_GPX)
    track_id = analysis["data"]["track_id"]

    forward = await track_tools.create_track_selection(
        track_id,
        "trk-0-seg-0",
        start_point_index=0,
        end_point_index=2,
    )
    reverse = await track_tools.create_track_selection(
        track_id,
        "trk-0-seg-0",
        start_point_index=2,
        end_point_index=0,
    )

    assert forward["success"] is True
    assert forward["data"]["point_count"] == 3
    forward_coordinates = forward["data"]["geojson"]["features"][0]["geometry"][
        "coordinates"
    ]
    reverse_coordinates = reverse["data"]["geojson"]["features"][0]["geometry"][
        "coordinates"
    ]
    assert reverse_coordinates == list(reversed(forward_coordinates))


@pytest.mark.asyncio
async def test_compare_selections_shows_disagreement_and_manual_exclusion(monkeypatch):
    monkeypatch.setattr(track_tools, "MAX_COMPARISON_PREVIEWS", 2)
    ids = []
    for offset in (0, 0.00003, 0.0005):
        gpx = f'<gpx><trk><trkseg><trkpt lat="{offset}" lon="0"/><trkpt lat="{offset}" lon="0.001"/></trkseg></trk></gpx>'
        analysis = await track_tools.analyze_gpx_track(gpx_xml=gpx)
        selection = await track_tools.create_track_selection(
            analysis["data"]["track_id"], "trk-0-seg-0", 1, 0
        )
        ids.append(selection["data"]["selection_id"])
    result = await track_tools.compare_track_selections(ids, [ids[2]])
    assert result["success"]
    data = result["data"]
    assert [trace["included"] for trace in data["traces"]] == [True, True, False]
    assert data["traces"][0]["start_point_index"] == 1
    assert (
        data["pairwise_disagreement"][1]["mean_distance_m"]
        > data["pairwise_disagreement"][0]["mean_distance_m"]
    )
    assert len(data["geojson"]["features"]) == 3
    assert data["pairwise_disagreement"][0]["mean_distance_m"] == pytest.approx(
        3.34, abs=0.02
    )
    (resource,) = await track_tools.mcp.read_resource(data["preview_uri"])
    assert resource.mime_type == "text/html"
    page = resource.content
    assert page.startswith("<!doctype html>") and page.rstrip().endswith("</html>")
    assert "excluded" in page and ids[2] in page and "pairwise_disagreement" in page
    assert not (await track_tools.compare_track_selections([ids[0], ids[0]]))["success"]
    assert not (await track_tools.compare_track_selections(ids, ["unknown"]))["success"]
    assert not (await track_tools.compare_track_selections(ids, [ids[0], ids[0]]))[
        "success"
    ]
    assert not (await track_tools.compare_track_selections([ids[0], "unknown"]))[
        "success"
    ]
    revised = (await track_tools.compare_track_selections(ids, []))["data"]
    assert all(trace["included"] for trace in revised["traces"])
    assert revised["pairwise_disagreement"] == data["pairwise_disagreement"]
    assert revised["preview_uri"] != data["preview_uri"]
    assert '"included": false' in track_tools.track_comparison_preview_resource(
        data["preview_uri"].rsplit("/", 1)[-1]
    )
    await track_tools.compare_track_selections(ids, [ids[1]])
    with pytest.raises(ValueError, match="compare the selections again"):
        track_tools.track_comparison_preview_resource(
            data["preview_uri"].rsplit("/", 1)[-1]
        )


def test_compare_measures_a_short_detour_on_the_full_target_line():
    from src.osm_edit_mcp.track_comparison import pairwise_distances

    # A 12 km survey has one 20 m side excursion between the coarse samples
    # a fixed 51-point resampling would take. The original vertices contain it.
    baseline = [(0.0, i * 0.001) for i in range(110)]
    detour = baseline[:2] + [(0.00018, 0.0011)] + baseline[2:]
    (pair,) = pairwise_distances([baseline, detour], ["original", "detour"])
    assert pair["max_distance_m"] == pytest.approx(20.02, abs=0.03)
    assert 0 < pair["mean_distance_m"] < 1


def test_compare_same_dateline_trace_in_reverse_with_different_point_density():
    from src.osm_edit_mcp.track_comparison import pairwise_distances

    sparse = [(0.0, 179.999), (0.0, -179.999)]
    dense = [(0.0, -179.999), (0.0, 180.0), (0.0, 179.999)]
    (pair,) = pairwise_distances([sparse, dense], ["sparse", "dense"])
    assert pair["max_distance_m"] == pytest.approx(0, abs=0.01)


@pytest.mark.asyncio
async def test_large_comparison_requests_smaller_ranges_before_computing(monkeypatch):
    from src.osm_edit_mcp import track_comparison

    def no_computation(*args):
        pytest.fail(
            "Excess comparison work must be rejected before measuring distances"
        )

    monkeypatch.setattr(track_comparison, "_directed_distances", no_computation)
    ids = ["range-1", "range-2"]
    with pytest.raises(ValueError, match="total points"):
        track_comparison.pairwise_distances([[(0, 0)] * 751] * 2, ids)
    # Under the point limit, but long enough to exceed the CPU budget.
    line = [(0.0, i * 0.004) for i in range(400)]
    for selection_id in ids:
        monkeypatch.setitem(
            track_tools._TRACK_SELECTIONS,
            selection_id,
            track_tools.TrackSelection(
                selection_id, "track", "segment", 0, 399, tuple(line), ()
            ),
        )
    result = await track_tools.compare_track_selections(ids)
    assert not result["success"]
    assert "shorter ranges" in result["detail"]


@pytest.mark.asyncio
async def test_track_selection_rejects_discontinuous_subsection():
    gpx = """<gpx><trk><trkseg>
      <trkpt lat="0" lon="0"/><trkpt lat="0" lon="0.001"/>
      <trkpt lat="1" lon="1"/>
    </trkseg></trk></gpx>"""
    analysis = await track_tools.analyze_gpx_track(gpx_xml=gpx)

    selected = await track_tools.create_track_selection(
        analysis["data"]["track_id"],
        "trk-0-seg-0",
        start_point_index=0,
        end_point_index=2,
    )

    assert selected["success"] is False
    assert "discontinuous" in selected["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "gpx",
    [
        "<gpx><trk>",
        '<gpx><trk><trkseg><trkpt lat="91" lon="0"/></trkseg></trk></gpx>',
        '<gpx><trk><trkseg><trkpt lat="x" lon="0"/></trkseg></trk></gpx>',
    ],
)
async def test_analyze_rejects_malformed_or_invalid_gpx(gpx):
    result = await track_tools.analyze_gpx_track(gpx_xml=gpx)

    assert result["success"] is False


@pytest.mark.asyncio
async def test_preview_rejects_restricted_or_unapproved_imagery_sources():
    restricted = await track_tools.preview_track_road_edit(
        action="create",
        changeset_comment="Add road",
        changeset_source="survey",
        evidence_kind="permitted_imagery",
        evidence_provider="Yandex Maps",
        segment_id="trk-0-seg-0",
        gpx_xml=SIMPLE_GPX,
        tags={"highway": "residential"},
    )
    unapproved = await track_tools.preview_track_road_edit(
        action="create",
        changeset_comment="Add road",
        changeset_source="survey",
        evidence_kind="permitted_imagery",
        evidence_provider="Unknown Imagery",
        segment_id="trk-0-seg-0",
        gpx_xml=SIMPLE_GPX,
        tags={"highway": "residential"},
    )

    assert restricted["success"] is False
    assert "not permitted" in restricted["detail"]
    assert unapproved["success"] is False
    assert "OSM_PERMITTED_IMAGERY_SOURCES" in unapproved["detail"]


@pytest.mark.asyncio
async def test_discontinuous_history_can_be_analyzed_but_not_used_for_editing():
    gpx = """<gpx><trk><trkseg>
      <trkpt lat="41" lon="44"/><trkpt lat="41.02" lon="44.02"/>
    </trkseg></trk></gpx>"""

    analysis = await track_tools.analyze_gpx_track(gpx_xml=gpx)
    candidates = await track_tools.suggest_track_road_candidates(
        segment_id="trk-0-seg-0", gpx_xml=gpx
    )
    preview = await track_tools.preview_track_road_edit(
        action="create",
        segment_id="trk-0-seg-0",
        changeset_comment="Add surveyed road",
        changeset_source="survey",
        gpx_xml=gpx,
        tags={"highway": "track"},
    )

    segment = analysis["data"]["segments"][0]
    assert analysis["success"] is True
    assert segment["discontinuity_count"] == 1
    assert any("crop or split" in warning for warning in segment["warnings"])
    assert candidates["success"] is False
    assert preview["success"] is False
    assert "discontinuous GPS" in candidates["detail"]


@pytest.mark.asyncio
async def test_limits_apply_to_bytes_and_raw_points(monkeypatch):
    monkeypatch.setattr(track_tools.config, "osm_track_max_file_bytes", 10)
    too_large = await track_tools.analyze_gpx_track(gpx_xml=SIMPLE_GPX)
    monkeypatch.setattr(track_tools.config, "osm_track_max_file_bytes", 10_000)
    monkeypatch.setattr(track_tools.config, "osm_track_max_points", 3)
    too_many_points = await track_tools.analyze_gpx_track(gpx_xml=SIMPLE_GPX)

    assert too_large["success"] is False
    # SIMPLE_GPX has four raw trkpt elements, even though one is a duplicate.
    assert too_many_points["success"] is False
    assert "track points" in too_many_points["detail"]


@pytest.mark.asyncio
async def test_track_path_is_restricted_to_import_directory(tmp_path, monkeypatch):
    import_dir = tmp_path / "imports"
    import_dir.mkdir()
    allowed = import_dir / "road.gpx"
    allowed.write_text(SIMPLE_GPX)
    outside = tmp_path / "outside.gpx"
    outside.write_text(SIMPLE_GPX)
    monkeypatch.setattr(track_tools.config, "osm_track_import_dir", import_dir)

    accepted = await track_tools.analyze_gpx_track(gpx_path="road.gpx")
    rejected = await track_tools.analyze_gpx_track(gpx_path=str(outside))

    assert accepted["success"] is True
    assert rejected["success"] is False
    assert "must stay inside" in rejected["detail"]


@pytest.mark.asyncio
async def test_symlink_cannot_escape_import_directory(tmp_path, monkeypatch):
    import_dir = tmp_path / "imports"
    import_dir.mkdir()
    outside = tmp_path / "outside.gpx"
    outside.write_text(SIMPLE_GPX)
    (import_dir / "escape.gpx").symlink_to(outside)
    monkeypatch.setattr(track_tools.config, "osm_track_import_dir", import_dir)

    result = await track_tools.analyze_gpx_track(gpx_path="escape.gpx")

    assert result["success"] is False
    assert "must stay inside" in result["detail"]


def test_simplification_preserves_endpoints():
    points = [(0.0, 0.0), (0.0, 0.00001), (0.0, 0.00002)]

    simplified = track_tools._simplify(points, 5.0)

    assert simplified == [points[0], points[-1]]


@pytest.mark.asyncio
async def test_nearby_highways_use_current_editing_api_map(monkeypatch):
    xml = """<osm>
      <node id="1" version="1" lat="41" lon="44"/>
      <node id="2" version="1" lat="41.001" lon="44.001"/>
      <node id="3" version="1" lat="41.002" lon="44.002"/>
      <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="track"/></way>
      <way id="20"><nd ref="2"/><nd ref="3"/><tag k="building" v="yes"/></way>
    </osm>"""
    client = MapClient(xml)
    monkeypatch.setattr(track_tools, "get_public_client", lambda: client)

    ways, nodes = await track_tools._nearby_highways(
        [(41.0, 44.0), (41.001, 44.001)], 30
    )

    assert [way["id"] for way in ways] == [10]
    assert set(nodes) == {1, 2}
    assert client.urls[0][0] == f"{track_tools.config.current_api_base_url}/map"


@pytest.mark.asyncio
async def test_candidate_suggestions_rank_and_preserve_explicit_selection(
    monkeypatch,
):
    ways = [
        {
            "type": "way",
            "id": 20,
            "nodes": [3, 4],
            "tags": {"highway": "service"},
            "geometry": [
                {"lat": 41.01, "lon": 44.01},
                {"lat": 41.02, "lon": 44.02},
            ],
        },
        {
            "type": "way",
            "id": 10,
            "nodes": [1, 2],
            "tags": {"highway": "residential"},
            "geometry": [
                {"lat": 41.0, "lon": 44.0},
                {"lat": 41.0002, "lon": 44.0002},
            ],
        },
    ]

    async def fake_nearby(points, radius):
        return ways, {}

    monkeypatch.setattr(track_tools, "_nearby_highways", fake_nearby)
    result = await track_tools.suggest_track_road_candidates(
        segment_id="trk-0-seg-0", gpx_xml=SIMPLE_GPX
    )

    assert result["success"] is True
    assert result["data"]["candidates"][0]["way_id"] == 10
    assert result["data"]["selection_required"] is True


@pytest.mark.asyncio
async def test_create_preview_requires_highway_tag(monkeypatch):
    async def fake_nearby(points, radius):
        return [], {}

    monkeypatch.setattr(track_tools, "_nearby_highways", fake_nearby)
    result = await track_tools.preview_track_road_edit(
        action="create",
        segment_id="trk-0-seg-0",
        changeset_comment="Add surveyed road",
        changeset_source="survey",
        gpx_xml=SIMPLE_GPX,
        tags={"surface": "gravel"},
    )

    assert result["success"] is False
    assert "highway=*" in result["detail"]


@pytest.mark.asyncio
async def test_create_preview_builds_geojson_and_expiring_proposal(
    monkeypatch,
):
    async def fake_nearby(points, radius):
        return [], {}

    client = FakeClient(
        get_responses={"/capabilities": FakeResponse(text=capabilities_xml())}
    )
    monkeypatch.setattr(track_tools, "_nearby_highways", fake_nearby)
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: client)

    result = await track_tools.preview_track_road_edit(
        action="create",
        segment_id="trk-0-seg-0",
        changeset_comment="Add surveyed road",
        changeset_source="survey",
        gpx_xml=SIMPLE_GPX,
        tags={"highway": "track", "surface": "gravel"},
    )

    assert result["success"] is True
    assert result["data"]["confirmation_required"] is True
    assert len(result["data"]["proposal_digest"]) == 64
    assert result["data"]["preview_uri"].startswith("ui://osm-edit/proposal/")
    assert result["data"]["operations"]["create_ways"][0]["tags"] == {
        "highway": "track",
        "surface": "gravel",
    }
    assert (
        result["data"]["proposed_geojson"]["features"][0]["geometry"]["type"]
        == "LineString"
    )
    assert result["data"]["expires_at_unix"] > time.time()
    preview_html = track_tools.proposal_preview_resource(result["data"]["proposal_id"])
    assert "<canvas" in preview_html
    assert "Current" in preview_html and "Proposed" in preview_html


@pytest.mark.asyncio
async def test_create_preview_inserts_shared_node_into_unambiguous_nearby_way(
    monkeypatch,
):
    gpx = """<gpx><trk><trkseg>
      <trkpt lat="0.00005" lon="0.001"/>
      <trkpt lat="0.001" lon="0.001"/>
    </trkseg></trk></gpx>"""
    nearby_way = {
        "id": 10,
        "nodes": [1, 2],
        "tags": {"highway": "residential", "name": "Existing Road"},
        "geometry": [
            {"lat": 0.0, "lon": 0.0},
            {"lat": 0.0, "lon": 0.002},
        ],
    }
    full_way = """<osm>
      <node id="1" version="2" lat="0" lon="0"/>
      <node id="2" version="3" lat="0" lon="0.002"/>
      <way id="10" version="7"><nd ref="1"/><nd ref="2"/>
        <tag k="highway" v="residential"/><tag k="name" v="Existing Road"/>
      </way>
    </osm>"""

    async def fake_nearby(points, radius):
        return [nearby_way], {}

    client = FakeClient(
        get_responses={
            "/way/10/full": FakeResponse(text=full_way),
            "/capabilities": FakeResponse(text=capabilities_xml()),
        }
    )
    monkeypatch.setattr(track_tools, "_nearby_highways", fake_nearby)
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: client)

    result = await track_tools.preview_track_road_edit(
        action="create",
        segment_id="trk-0-seg-0",
        changeset_comment="Add connected surveyed road",
        changeset_source="survey",
        gpx_xml=gpx,
        tags={"highway": "service"},
        simplify_tolerance_m=0,
    )

    assert result["success"] is True
    assert result["data"]["summary"]["modified_ways"] == 1
    connection = result["data"]["endpoint_way_connections"][0]
    assert connection["endpoint"] == "start"
    assert connection["way_id"] == 10
    assert connection["status"] == "planned"
    assert result["data"]["dangling_endpoints"][0]["endpoint"] == "end"
    proposal = track_tools._PROPOSALS[result["data"]["proposal_id"]].payload
    shared_ref = proposal["create_ways"][0]["node_ids"][0]
    modified_way = proposal["modify_ways"][0]
    assert shared_ref < 0
    assert modified_way["node_ids"] == [1, shared_ref, 2]
    assert modified_way["tags"]["name"] == "Existing Road"
    assert proposal["snapshot_ways"]["10"]["version"] == 7
    assert result["data"]["current_geojson"]["features"]
    assert any(
        "insert a shared node" in warning for warning in result["data"]["warnings"]
    )

    osm_change = ET.fromstring(track_tools._build_osm_change(proposal, 123))
    created_way_refs = [
        int(node.get("ref")) for node in osm_change.findall("./create/way/nd")
    ]
    modified_way_refs = [
        int(node.get("ref")) for node in osm_change.findall("./modify/way/nd")
    ]
    assert shared_ref in created_way_refs
    assert shared_ref in modified_way_refs


@pytest.mark.asyncio
async def test_create_preview_blocks_ambiguous_endpoint_way_connection(monkeypatch):
    gpx = """<gpx><trk><trkseg>
      <trkpt lat="0.00005" lon="0.001"/>
      <trkpt lat="0.001" lon="0.001"/>
    </trkseg></trk></gpx>"""
    ways = [
        {
            "id": 10,
            "nodes": [1, 2],
            "tags": {"highway": "residential"},
            "geometry": [
                {"lat": 0.0, "lon": 0.0},
                {"lat": 0.0, "lon": 0.002},
            ],
        },
        {
            "id": 20,
            "nodes": [3, 4],
            "tags": {"highway": "service"},
            "geometry": [
                {"lat": 0.0001, "lon": 0.0},
                {"lat": 0.0001, "lon": 0.002},
            ],
        },
    ]

    async def fake_nearby(points, radius):
        return ways, {}

    client = FakeClient(
        get_responses={"/capabilities": FakeResponse(text=capabilities_xml())}
    )
    monkeypatch.setattr(track_tools, "_nearby_highways", fake_nearby)
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: client)

    result = await track_tools.preview_track_road_edit(
        action="create",
        segment_id="trk-0-seg-0",
        changeset_comment="Add connected surveyed road",
        changeset_source="survey",
        gpx_xml=gpx,
        tags={"highway": "service"},
        simplify_tolerance_m=0,
    )

    assert result["success"] is False
    assert "ambiguously close" in result["data"]["blocking_issues"][0]
    connection = result["data"]["endpoint_way_connections"][0]
    assert connection["status"] == "ambiguous"
    assert connection["candidate_way_ids"] == [10, 20]


@pytest.mark.asyncio
async def test_update_preview_splices_contiguous_way_chain(monkeypatch):
    way_10 = make_way(
        10,
        [1, 2, 3],
        [(0.0, 0.0), (0.0, 0.001), (0.0, 0.002)],
        {"highway": "residential", "name": "Old Road"},
    )
    way_11 = make_way(
        11,
        [3, 4, 5],
        [(0.0, 0.002), (0.0, 0.003), (0.0, 0.004)],
        {"highway": "residential", "name": "Old Road"},
    )
    gpx = """<gpx><trk><trkseg>
      <trkpt lat="0" lon="0"/><trkpt lat="0.0001" lon="0.001"/>
      <trkpt lat="0" lon="0.002"/><trkpt lat="0.0001" lon="0.003"/>
      <trkpt lat="0" lon="0.004"/>
    </trkseg></trk></gpx>"""

    async def fake_fetch(client, way_id):
        return way_10 if way_id == 10 else way_11

    async def fake_limits(client):
        return 2000, 10000

    async def unprotected(client, node):
        return False

    monkeypatch.setattr(track_tools, "_fetch_way_full", fake_fetch)
    monkeypatch.setattr(track_tools, "_fetch_api_limits", fake_limits)
    monkeypatch.setattr(track_tools, "_node_is_protected", unprotected)
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: FakeClient())

    result = await track_tools.preview_track_road_edit(
        action="update",
        segment_id="trk-0-seg-0",
        changeset_comment="Realign road from GPS survey",
        changeset_source="survey",
        gpx_xml=gpx,
        target_way_ids=[10, 11],
        simplify_tolerance_m=0,
    )

    assert result["success"] is True
    proposal = track_tools._PROPOSALS[result["data"]["proposal_id"]].payload
    assert [way["id"] for way in proposal["modify_ways"]] == [10, 11]
    assert proposal["modify_ways"][0]["tags"]["name"] == "Old Road"
    assert 3 in proposal["preserved_nodes"]
    assert {node["id"] for node in proposal["delete_nodes"]} == {2, 4}
    assert result["data"]["conditional_deletions"] == [2, 4]
    proposal_id = result["data"]["proposal_id"]
    reopened = await edit_tools.get_edit_proposal(proposal_id)
    assert reopened["data"]["conditional_deletions"] == [2, 4]
    html = track_tools.proposal_preview_resource(proposal_id)
    assert "Delete 2 nodes only if unused" in html
    change = ET.fromstring(track_tools._build_osm_change(proposal, 77))
    assert change.find("delete").get("if-unused") == "true"


@pytest.mark.asyncio
async def test_update_preview_handles_reversed_partial_track_and_protected_node(
    monkeypatch,
):
    way = make_way(
        10,
        [1, 2, 3, 4, 5],
        [
            (0.0, 0.0),
            (0.0, 0.001),
            (0.0, 0.002),
            (0.0, 0.003),
            (0.0, 0.004),
        ],
    )
    # Recorded in reverse, covering only node 4 back to node 2.
    gpx = """<gpx><trk><trkseg>
      <trkpt lat="0" lon="0.003"/><trkpt lat="0.00005" lon="0.002"/>
      <trkpt lat="0" lon="0.001"/>
    </trkseg></trk></gpx>"""

    async def fake_fetch(client, way_id):
        return way

    async def fake_limits(client):
        return 2000, 10000

    async def protect_middle(client, node):
        return node["id"] == 3

    monkeypatch.setattr(track_tools, "_fetch_way_full", fake_fetch)
    monkeypatch.setattr(track_tools, "_fetch_api_limits", fake_limits)
    monkeypatch.setattr(track_tools, "_node_is_protected", protect_middle)
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: FakeClient())

    result = await track_tools.preview_track_road_edit(
        action="update",
        segment_id="trk-0-seg-0",
        changeset_comment="Realign part of road",
        changeset_source="survey",
        gpx_xml=gpx,
        target_way_ids=[10],
        simplify_tolerance_m=0,
    )

    assert result["success"] is True
    proposal = track_tools._PROPOSALS[result["data"]["proposal_id"]].payload
    proposed_ids = proposal["modify_ways"][0]["node_ids"]
    assert proposed_ids[0] == 1
    assert proposed_ids[-1] == 5
    assert 3 in proposed_ids
    assert proposal["delete_nodes"] == []


def test_osm_change_uses_negative_ids_versions_and_conditional_deletes():
    payload = {
        "create_nodes": [{"id": -1, "lat": 1.0, "lon": 2.0, "tags": {}}],
        "create_ways": [
            {"id": -100, "node_ids": [5, -1], "tags": {"highway": "track"}}
        ],
        "modify_ways": [
            {"id": 9, "version": 4, "node_ids": [5, -1], "tags": {"name": "A&B"}}
        ],
        "delete_nodes": [{"id": 6, "version": 2, "lat": 1.1, "lon": 2.1}],
    }

    xml = track_tools._build_osm_change(payload, 123)
    root = ET.fromstring(xml)

    assert root.find("./create/node").get("id") == "-1"
    assert root.find("./modify/way").get("version") == "4"
    assert root.find("./delete").get("if-unused") == "true"
    assert root.find("./modify/way/tag").get("v") == "A&B"


@pytest.mark.asyncio
async def test_apply_requires_confirmation():
    result = await track_tools.apply_track_road_edit(
        "anything",
        "not-reviewed",
        confirm=False,
        context=AcceptingContext("not-reviewed"),
    )

    assert result["success"] is False
    assert result["error"] == "Confirmation required"


@pytest.mark.asyncio
async def test_compatibility_apply_requires_exact_digest():
    proposal = track_tools._store_proposal({"blocking_issues": []})

    result = await track_tools.apply_track_road_edit(
        proposal.proposal_id,
        "wrong-digest",
        confirm=True,
        context=AcceptingContext("wrong-digest"),
    )

    assert result["success"] is False
    assert result["error"] == "Proposal digest mismatch"


@pytest.mark.asyncio
async def test_compatibility_apply_always_uses_host_elicitation(monkeypatch):
    proposal = track_tools._store_proposal(
        {"blocking_issues": [], "summary": {"new_ways": 1}}
    )
    context = AcceptingContext(proposal.digest)

    async def fake_apply(proposal_id, proposal_digest, changeset_id=None):
        return {"success": True, "proposal_digest": proposal_digest}

    monkeypatch.setattr(track_tools, "_apply_osm_edit_internal", fake_apply)
    monkeypatch.setattr(track_tools.config, "osm_require_host_confirmation", False)

    result = await track_tools.apply_track_road_edit(
        proposal.proposal_id,
        proposal.digest,
        confirm=True,
        context=context,
    )

    assert result["success"] is True
    assert proposal.digest in context.message
    assert "Changeset: create a new one" in context.message


@pytest.mark.asyncio
async def test_compatibility_apply_rejects_non_development_target(monkeypatch):
    monkeypatch.setattr(track_tools.config, "osm_use_dev_api", False)

    result = await track_tools.apply_track_road_edit(
        "anything",
        "not-reviewed",
        confirm=True,
        context=AcceptingContext("not-reviewed"),
    )

    assert result["success"] is False
    assert result["error"] == "Development API required"


@pytest.mark.asyncio
async def test_apply_rejects_expired_proposal(monkeypatch):
    proposal = track_tools._store_proposal({"blocking_issues": []})
    monkeypatch.setattr(time, "time", lambda: proposal.expires_at)

    result = await track_tools.apply_track_road_edit(
        proposal.proposal_id,
        proposal.digest,
        confirm=True,
        context=AcceptingContext(proposal.digest),
    )

    assert result["success"] is False
    assert result["error"] == "Unknown or expired proposal"


@pytest.mark.asyncio
async def test_version_validation_rejects_node_changed_after_preview():
    client = FakeClient(
        get_responses={
            "/node/5": FakeResponse(
                text='<osm><node id="5" version="2" lat="1" lon="2"/></osm>'
            )
        }
    )
    payload = {
        "snapshot_ways": {},
        "snapshot_nodes": {"5": {"version": 1}},
        "delete_nodes": [],
    }

    with pytest.raises(ValueError, match="changed after preview"):
        await track_tools._validate_proposal_versions(client, payload)


@pytest.mark.asyncio
async def test_version_validation_rejects_new_or_changed_highway_in_bbox(
    monkeypatch,
):
    payload = {
        "context_points": [(1.0, 2.0), (1.1, 2.1)],
        "context_radius_m": 30.0,
        "context_highways": {},
        "snapshot_ways": {},
        "snapshot_nodes": {},
        "delete_nodes": [],
    }

    async def changed_context(points, radius):
        return [
            {
                "id": 10,
                "version": 1,
                "nodes": [1, 2],
                "tags": {"highway": "service"},
            }
        ], {}

    monkeypatch.setattr(track_tools, "_nearby_highways", changed_context)

    with pytest.raises(ValueError, match="affected area changed"):
        await track_tools._validate_proposal_versions(FakeClient(), payload)


@pytest.mark.asyncio
async def test_owned_changeset_uses_structured_reserved_metadata():
    class PutClient:
        request = None

        async def put(self, url, **kwargs):
            self.request = (url, kwargs)
            return FakeResponse(text="77")

    client = PutClient()
    changeset_id = await track_tools._create_owned_changeset(
        client,
        {
            "changeset_comment": 'Add A&B "road"',
            "changeset_source": "survey & local knowledge",
        },
    )
    root = ET.fromstring(client.request[1]["content"])
    tags = {tag.get("k"): tag.get("v") for tag in root.findall(".//changeset/tag")}

    assert changeset_id == 77
    assert tags["comment"] == 'Add A&B "road"'
    assert tags["source"] == "survey & local knowledge"
    assert tags["created_by"].startswith("osm-edit-mcp/")


ROAD_NODE_ROW_1 = '<node old_id="-1" new_id="101" new_version="1"/>'
ROAD_NODE_ROW_2 = '<node old_id="-2" new_id="102" new_version="1"/>'
ROAD_WAY_ROW = '<way old_id="-100" new_id="201" new_version="1"/>'


@pytest.mark.parametrize(
    "row",
    [
        '<way old_id="201" new_version="4"/>',
        '<node old_id="101" new_id="101"/>',
        '<node old_id="101" new_id="101" new_version="0"/>',
    ],
)
def test_diff_parser_rejects_partial_rows_instead_of_inferring_ids_or_deletions(row):
    with pytest.raises(ValueError):
        track_tools._parse_diff_result(f"<diffResult>{row}</diffResult>")


def test_diff_parser_accepts_osm_old_id_only_deletion():
    rows = track_tools._parse_diff_result(
        '<diffResult><node old_id="101"/></diffResult>'
    )
    assert rows == [{"type": "node", "old_id": 101, "new_id": 101, "new_version": 0}]


def diff_xml(*rows):
    return (
        '<diffResult generator="test" version="0.6">' + "".join(rows) + "</diffResult>"
    )


class RoadUploadClient(FakeClient):
    def __init__(self):
        super().__init__(
            get_responses={
                "/node/101/1": FakeResponse(
                    text='<osm><node id="101" version="1" changeset="77" visible="true" '
                    'lat="1.0" lon="2.0"/></osm>'
                ),
                "/node/102/1": FakeResponse(
                    text='<osm><node id="102" version="1" changeset="77" visible="true" '
                    'lat="1.1" lon="2.1"/></osm>'
                ),
                "/way/201/1": FakeResponse(
                    text='<osm><way id="201" version="1" changeset="77" visible="true">'
                    '<nd ref="101"/><nd ref="102"/><tag k="highway" v="track"/>'
                    "</way></osm>"
                ),
                "/changeset/77/download": FakeResponse(text="<osmChange/>"),
            },
            post_response=FakeResponse(
                text=diff_xml(ROAD_NODE_ROW_1, ROAD_NODE_ROW_2, ROAD_WAY_ROW)
            ),
        )
        self.puts = []
        self.gets = []

    async def get(self, url):
        self.gets.append(url)
        return await super().get(url)

    async def put(self, url, **kwargs):
        self.puts.append(url)
        if url.endswith("/changeset/create"):
            return FakeResponse(text="77")
        if url.endswith("/changeset/77/close"):
            return FakeResponse()
        pytest.fail(f"Unexpected PUT {url}")

    async def post(self, url, **kwargs):
        # Let a second caller claim the proposal while the first upload is in flight.
        await asyncio.sleep(0)
        return await super().post(url, **kwargs)


@pytest.fixture
def road_upload(tmp_path, monkeypatch):
    payload = {
        "action": "create",
        "track_hash": "abc",
        "segment_id": "trk-0-seg-0",
        "changeset_comment": "Add road",
        "changeset_source": "survey",
        "create_nodes": [
            {"id": -1, "lat": 1.0, "lon": 2.0, "tags": {}},
            {"id": -2, "lat": 1.1, "lon": 2.1, "tags": {}},
        ],
        "create_ways": [
            {"id": -100, "node_ids": [-1, -2], "tags": {"highway": "track"}}
        ],
        "modify_ways": [],
        "delete_nodes": [],
        "snapshot_ways": {},
        "snapshot_nodes": {},
        "warnings": [],
        "blocking_issues": [],
        "summary": {"new_nodes": 2, "new_ways": 1},
    }
    store = ProposalStore(tmp_path / "proposals.sqlite3")
    monkeypatch.setattr(track_tools, "_PROPOSAL_STORE", store)
    monkeypatch.setattr(edit_tools, "_PROPOSAL_STORE", store)
    monkeypatch.setattr(track_tools, "_PROPOSALS", {})
    client = RoadUploadClient()
    for module in (track_tools, write_tools):
        monkeypatch.setattr(
            module, "load_oauth_token", lambda: {"access_token": "test"}
        )
        monkeypatch.setattr(module, "get_authenticated_client", lambda: client)
    monkeypatch.setattr(edit_tools, "get_public_client", lambda: client)
    return track_tools._store_proposal(payload, verified_osm_uid=123), client


@pytest.mark.asyncio
async def test_apply_uploads_mocked_diff_and_closes_owned_changeset(road_upload):
    proposal, client = road_upload
    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context=AcceptingContext(proposal.digest)
    )

    assert result["success"] is True
    receipt = result["data"]
    assert receipt["changeset_id"] == 77
    assert receipt["changeset_closed"] is True
    assert receipt["verification"]["status"] == "verified"
    assert len(receipt["verification"]["verified"]) == 3
    assert receipt["diff_results"][-1]["new_id"] == 201
    assert client.puts[0].endswith("/changeset/create")
    assert client.puts[1].endswith("/changeset/77/close")
    assert client.posts[0][0].endswith("/changeset/77/upload")
    osm_change = ET.fromstring(client.posts[0][1]["content"])
    assert [n.get("id") for n in osm_change.findall("./create/node")] == ["-1", "-2"]
    assert osm_change.find("./create/way").get("id") == "-100"
    assert {url.split("/api/0.6/")[-1] for url in client.gets} == {
        "node/101/1",
        "node/102/1",
        "way/201/1",
    }
    durable = ProposalStore(track_tools._PROPOSAL_STORE.path).get(proposal.proposal_id)
    assert durable.status == "APPLIED"
    assert durable.receipt == receipt
    again = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context=AcceptingContext(proposal.digest)
    )
    assert again["success"] and again["data"] == receipt
    assert len(client.posts) == 1


@pytest.mark.asyncio
async def test_concurrent_apply_never_uploads_the_same_proposal_twice(road_upload):
    proposal, client = road_upload
    results = await asyncio.gather(
        *(
            track_tools.apply_track_road_edit(
                proposal.proposal_id,
                proposal.digest,
                confirm=True,
                context=AcceptingContext(proposal.digest),
            )
            for _ in range(2)
        )
    )

    assert len(client.posts) == 1
    assert sum(url.endswith("/changeset/create") for url in client.puts) == 1
    assert sum(result["success"] for result in results) == 1


@pytest.mark.asyncio
async def test_concurrent_identity_failure_cannot_finish_another_road_upload(
    road_upload, monkeypatch
):
    proposal, client = road_upload
    in_flight = asyncio.Event()
    release = asyncio.Event()
    post = client.post

    async def hold_upload(*args, **kwargs):
        in_flight.set()
        await release.wait()
        return await post(*args, **kwargs)

    async def identity_unavailable(client):
        raise httpx.ReadTimeout("identity not available")

    # The optional development-only confirmation would reject the competing call
    # before it reaches the identity lookup. Exercise that lookup while applying.
    monkeypatch.setattr(track_tools.config, "osm_require_host_confirmation", False)
    monkeypatch.setattr(client, "post", hold_upload)
    first = asyncio.create_task(
        track_tools.apply_osm_edit(
            proposal.proposal_id,
            proposal.digest,
            context=AcceptingContext(proposal.digest),
        )
    )
    try:
        await asyncio.wait_for(in_flight.wait(), timeout=5)
        monkeypatch.setattr(track_tools, "verify_write_identity", identity_unavailable)
        second = await track_tools.apply_osm_edit(
            proposal.proposal_id,
            proposal.digest,
            context=AcceptingContext(proposal.digest),
        )
        assert not second["success"]
        assert (
            track_tools._PROPOSAL_STORE.get(proposal.proposal_id).status == "APPLYING"
        )
    finally:
        release.set()
        result = await first
    assert result["success"]
    assert track_tools._PROPOSAL_STORE.get(proposal.proposal_id).status == "APPLIED"
    assert len(client.posts) == 1


@pytest.mark.parametrize(
    "upload_response,failed_readback",
    [
        pytest.param(FakeResponse(502, "Bad Gateway"), False, id="upload-502"),
        pytest.param(FakeResponse(text=""), False, id="empty-body"),
        pytest.param(FakeResponse(text=diff_xml()), False, id="empty-mapping"),
        pytest.param(
            FakeResponse(text=diff_xml(ROAD_NODE_ROW_1, ROAD_WAY_ROW)),
            False,
            id="missing-node",
        ),
        pytest.param(FakeResponse(text="<diffResult"), False, id="malformed-xml"),
        pytest.param(
            FakeResponse(
                text=diff_xml(
                    ROAD_NODE_ROW_1, ROAD_NODE_ROW_2, ROAD_NODE_ROW_1, ROAD_WAY_ROW
                )
            ),
            False,
            id="duplicate-mapping",
        ),
        pytest.param(
            FakeResponse(text=diff_xml(ROAD_NODE_ROW_1, ROAD_NODE_ROW_2, ROAD_WAY_ROW)),
            True,
            id="version-readback-unavailable",
        ),
    ],
)
@pytest.mark.asyncio
async def test_road_upload_with_uncertain_evidence_is_not_repeated_after_restart(
    road_upload, monkeypatch, upload_response, failed_readback
):
    proposal, client = road_upload
    client.post_response = upload_response
    if failed_readback:
        client.get_responses["/way/201/1"] = FakeResponse(503)
    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context=AcceptingContext(proposal.digest)
    )
    assert not result["success"]
    assert result["proposal_status"] == "RECONCILE_REQUIRED"

    reopened = ProposalStore(track_tools._PROPOSAL_STORE.path)
    durable = reopened.get(proposal.proposal_id)
    assert durable.status == "RECONCILE_REQUIRED"
    assert durable.changeset_id == 77
    if upload_response.text.endswith("</diffResult>"):
        assert isinstance(durable.receipt["diff_results"], list)
        assert durable.receipt["verification"]["status"] == "verification_incomplete"
        assert durable.receipt["verification"]["failures"]

    monkeypatch.setattr(track_tools, "_PROPOSAL_STORE", reopened)
    monkeypatch.setattr(track_tools, "_PROPOSALS", {})
    repeated = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context=AcceptingContext(proposal.digest)
    )
    assert not repeated["success"]
    assert len(client.posts) == 1
    assert sum(url.endswith("/changeset/create") for url in client.puts) == 1


@pytest.mark.asyncio
async def test_verify_historically_applied_road_with_partial_receipt_after_restart(
    road_upload, monkeypatch
):
    proposal, client = road_upload
    # The listed node still exists at the claimed version. Verifying just that
    # subset used to report success for the entire road.
    client.get_responses["/node/101"] = client.get_responses["/node/101/1"]
    store = track_tools._PROPOSAL_STORE
    store.claim(proposal.proposal_id, proposal.digest, proposal.api_target, 123)
    store.set_changeset_id(proposal.proposal_id, 77)
    store.finish(
        proposal.proposal_id,
        "APPLIED",
        receipt={
            "changeset_id": 77,
            "proposal_digest": proposal.digest,
            "diff_results": [
                {"type": "node", "old_id": -1, "new_id": 101, "new_version": 1}
            ],
            "verification": {"status": "verified", "failures": []},
        },
    )
    reopened = ProposalStore(store.path)
    monkeypatch.setattr(track_tools, "_PROPOSALS", {})
    monkeypatch.setattr(track_tools, "_PROPOSAL_STORE", reopened)
    monkeypatch.setattr(edit_tools, "_PROPOSAL_STORE", reopened)

    result = await edit_tools.verify_osm_edit(proposal.proposal_id)
    assert not result["success"]
    assert result["data"]["verification"]["status"] == "verification_incomplete"
    assert result["data"]["verification"]["failures"]
    await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context=AcceptingContext(proposal.digest)
    )
    assert client.posts == []


@pytest.mark.asyncio
async def test_applied_road_without_a_receipt_never_reuploads_after_restart(
    road_upload, monkeypatch
):
    proposal, client = road_upload
    store = track_tools._PROPOSAL_STORE
    store.claim(proposal.proposal_id, proposal.digest, proposal.api_target, 123)
    store.set_changeset_id(proposal.proposal_id, 77)
    store.finish(proposal.proposal_id, "APPLIED")

    reopened = ProposalStore(store.path)
    monkeypatch.setattr(track_tools, "_PROPOSALS", {})
    monkeypatch.setattr(track_tools, "_PROPOSAL_STORE", reopened)
    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context=AcceptingContext(proposal.digest)
    )
    assert not result["success"]
    assert client.puts == []
    assert client.posts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("read_error", [httpx.ReadTimeout, httpx.DecodingError])
async def test_interrupted_upload_response_requires_reconciliation(
    monkeypatch, read_error
):
    payload = {
        "action": "create",
        "track_hash": "abc",
        "segment_id": "trk-0-seg-0",
        "changeset_comment": "Add road",
        "changeset_source": "survey",
        "create_nodes": [
            {"id": -1, "lat": 1.0, "lon": 2.0, "tags": {}},
            {"id": -2, "lat": 1.1, "lon": 2.1, "tags": {}},
        ],
        "create_ways": [
            {"id": -100, "node_ids": [-1, -2], "tags": {"highway": "track"}}
        ],
        "modify_ways": [],
        "delete_nodes": [],
        "snapshot_ways": {},
        "snapshot_nodes": {},
        "warnings": [],
        "blocking_issues": [],
        "summary": {"new_nodes": 2, "new_ways": 1},
    }
    proposal = track_tools._store_proposal(payload)

    class TimeoutClient(FakeClient):
        async def post(self, url, **kwargs):
            self.posts.append((url, kwargs))
            raise read_error("outcome unknown")

    client = TimeoutClient(
        get_responses={
            "/changeset/77/download": FakeResponse(
                text='<osmChange><create><way id="201" version="1"/></create></osmChange>'
            )
        }
    )

    async def fake_create(client, payload):
        return 77

    async def fake_close(changeset_id):
        return {"success": True}

    async def fake_identity(client):
        return {"user_id": 123, "username": "test", "permissions": ["write_api"]}

    monkeypatch.setattr(track_tools, "load_oauth_token", lambda: {"access_token": "x"})
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: client)
    monkeypatch.setattr(track_tools, "_create_owned_changeset", fake_create)
    monkeypatch.setattr(track_tools, "close_changeset", fake_close)
    monkeypatch.setattr(track_tools, "verify_write_identity", fake_identity)

    result = await track_tools.apply_track_road_edit(
        proposal.proposal_id,
        proposal.digest,
        confirm=True,
        context=AcceptingContext(proposal.digest),
    )
    repeated = await track_tools.apply_track_road_edit(
        proposal.proposal_id,
        proposal.digest,
        confirm=True,
        context=AcceptingContext(proposal.digest),
    )

    assert result["success"] is False
    assert result["proposal_status"] == "RECONCILE_REQUIRED"
    assert result["reconciliation"]["status"] == "changeset_contains_elements"
    assert repeated["success"] is False
    assert len(client.posts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["upload", "diagnostic_read"])
async def test_cancel_after_sending_road_upload_preserves_uncertain_status(
    road_upload, monkeypatch, stage
):
    proposal, client = road_upload
    reached = asyncio.Event()

    async def pause(*args, **kwargs):
        reached.set()
        await asyncio.Future()

    if stage == "upload":

        async def post(url, **kwargs):
            client.posts.append((url, kwargs))
            await pause()

        monkeypatch.setattr(client, "post", post)
    else:
        client.post_response = FakeResponse(text="<diffResult/>")
        monkeypatch.setattr(track_tools, "_inspect_changeset_download", pause)

    async def apply():
        return await track_tools.apply_osm_edit(
            proposal.proposal_id,
            proposal.digest,
            context=AcceptingContext(proposal.digest),
        )

    task = asyncio.create_task(apply())
    await asyncio.wait_for(reached.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    stored = ProposalStore(track_tools._PROPOSAL_STORE.path).get(proposal.proposal_id)
    assert stored.status == "RECONCILE_REQUIRED"
    assert stored.changeset_id == 77
    assert not (await apply())["success"]
    assert len(client.posts) == 1


@pytest.mark.asyncio
async def test_apply_osm_edit_binds_host_confirmation_to_exact_digest(monkeypatch):
    proposal = track_tools._store_proposal(
        {"blocking_issues": [], "summary": {"new_ways": 1}}
    )

    class Confirmation:
        action = "accept"
        data = track_tools.ApplyConfirmation(
            confirm=True, proposal_digest=proposal.digest
        )

    class Context:
        message = None

        async def elicit(self, message, schema):
            self.message = message
            return Confirmation()

    context = Context()

    async def fake_apply(proposal_id, proposal_digest, changeset_id=None):
        return {
            "success": True,
            "data": {
                "proposal_id": proposal_id,
                "proposal_digest": proposal_digest,
            },
        }

    monkeypatch.setattr(track_tools, "_apply_osm_edit_internal", fake_apply)
    monkeypatch.setattr(track_tools.config, "osm_require_host_confirmation", True)

    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context
    )

    assert result["success"] is True
    assert proposal.digest in context.message


@pytest.mark.asyncio
async def test_apply_osm_edit_fails_closed_when_host_cannot_elicit(monkeypatch):
    proposal = track_tools._store_proposal(
        {"blocking_issues": [], "summary": {"new_ways": 1}}
    )

    class Context:
        async def elicit(self, message, schema):
            raise RuntimeError("elicitation unsupported")

    monkeypatch.setattr(track_tools.config, "osm_require_host_confirmation", True)

    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, Context()
    )

    assert result["success"] is False
    assert result["error"] == "Host confirmation unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["restored", "missing", "wrong_account", "wrong_changeset"]
)
async def test_saved_road_diff_recovery_needs_matching_versions_and_identity(
    road_upload, monkeypatch, case
):
    proposal, client = road_upload
    original = client.get_responses["/way/201/1"]
    client.get_responses["/way/201/1"] = FakeResponse(503)
    if case == "missing":
        client.post_response = FakeResponse(502)
    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, AcceptingContext(proposal.digest)
    )
    assert result["proposal_status"] == "RECONCILE_REQUIRED"
    writes = list(client.puts)
    reopened = ProposalStore(track_tools._PROPOSAL_STORE.path)
    monkeypatch.setattr(track_tools, "_PROPOSAL_STORE", reopened)
    monkeypatch.setattr(edit_tools, "_PROPOSAL_STORE", reopened)
    monkeypatch.setattr(edit_tools, "get_authenticated_client", lambda: client)

    async def identity(client):
        return {"user_id": 456 if case == "wrong_account" else 123}

    monkeypatch.setattr(edit_tools, "verify_write_identity", identity)
    if case == "wrong_changeset":
        original.text = original.text.replace('changeset="77"', 'changeset="88"')
    client.get_responses["/way/201/1"] = original
    result = await edit_tools.verify_osm_edit(proposal.proposal_id)
    assert result["success"] == (case == "restored"), result
    assert result["data"]["changeset_url"].endswith("/changeset/77")
    stored = reopened.get(proposal.proposal_id)
    if case == "restored":
        assert stored.status == "APPLIED"
        assert stored.receipt["verification"]["status"] == "verified"
        assert (await edit_tools.verify_osm_edit(proposal.proposal_id))["success"]
    else:
        assert stored.status == "RECONCILE_REQUIRED"
        assert "Do not repeat" in result["next_steps"][0]
    assert len(client.posts) == 1 and client.puts == writes


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_blocked_road_has_no_confirmation_prompt(legacy):
    proposal = track_tools._store_proposal(
        {"action": "create", "blocking_issues": ["unresolved crossing"], "summary": {}}
    )
    context = AcceptingContext(proposal.digest)
    if legacy:
        result = await track_tools.apply_track_road_edit(
            proposal.proposal_id, proposal.digest, True, context
        )
    else:
        result = await track_tools.apply_osm_edit(
            proposal.proposal_id, proposal.digest, context
        )
    assert not result["success"]
    assert result["blocking_issues"] == ["unresolved crossing"]
    assert not context.message


@pytest.mark.asyncio
async def test_crash_during_readback_recovers_saved_diff_without_another_upload(
    road_upload, monkeypatch
):
    proposal, client = road_upload

    class SimulatedExit(BaseException):
        """Exit the request without executing its exception recovery handlers."""

    async def exit_before_readback(*args):
        raise SimulatedExit

    monkeypatch.setattr(track_tools, "verify_versioned_upload", exit_before_readback)
    with pytest.raises(SimulatedExit):
        await track_tools.apply_osm_edit(
            proposal.proposal_id, proposal.digest, AcceptingContext(proposal.digest)
        )

    reopened = ProposalStore(track_tools._PROPOSAL_STORE.path)
    pending = reopened.get(proposal.proposal_id)
    assert pending.status == "APPLYING"
    assert pending.receipt["diff_results"][-1]["new_id"] == 201
    assert pending.receipt["verification"] is None
    monkeypatch.setattr(edit_tools, "_PROPOSAL_STORE", reopened)
    monkeypatch.setattr(edit_tools, "get_authenticated_client", lambda: client)
    monkeypatch.setattr(
        edit_tools, "verify_write_identity", track_tools.verify_write_identity
    )
    recovered = await edit_tools.verify_osm_edit(proposal.proposal_id)
    assert recovered["success"] and recovered["status"] == "APPLIED"
    assert (
        reopened.get(proposal.proposal_id).receipt["verification"]["status"]
        == "verified"
    )
    assert len(client.posts) == 1


@pytest.mark.asyncio
async def test_verification_without_acknowledgement_preserves_active_claim(road_upload):
    proposal, client = road_upload
    store = track_tools._PROPOSAL_STORE
    store.claim(proposal.proposal_id, proposal.digest, proposal.api_target, 123)
    store.set_changeset_id(proposal.proposal_id, 77)
    result = await edit_tools.verify_osm_edit(proposal.proposal_id)
    assert not result["success"] and "Do not repeat" in result["next_steps"][0]
    assert store.get(proposal.proposal_id).status == "APPLYING"
    assert not client.posts


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_read", [False, True])
async def test_concurrent_verification_preserves_the_first_verified_receipt(
    road_upload, monkeypatch, failed_read
):
    proposal, client = road_upload
    second_store = ProposalStore(track_tools._PROPOSAL_STORE.path)
    monkeypatch.setattr(edit_tools, "_PROPOSAL_STORE", second_store)
    monkeypatch.setattr(edit_tools, "get_authenticated_client", lambda: client)
    monkeypatch.setattr(
        edit_tools, "verify_write_identity", track_tools.verify_write_identity
    )
    monkeypatch.setattr(track_tools, "get_public_client", lambda: client)
    waiting, resume = asyncio.Event(), asyncio.Event()
    fetch = client.get

    async def pause_first_read(url):
        if url.endswith("/node/101/1") and not waiting.is_set():
            waiting.set()
            await resume.wait()
            if failed_read:
                return FakeResponse(503)
        return await fetch(url)

    monkeypatch.setattr(client, "get", pause_first_read)
    uploading = asyncio.create_task(
        track_tools.apply_osm_edit(
            proposal.proposal_id, proposal.digest, AcceptingContext(proposal.digest)
        )
    )
    try:
        await asyncio.wait_for(waiting.wait(), timeout=5)
        verified = await edit_tools.verify_osm_edit(proposal.proposal_id)
        assert verified["success"] and verified["status"] == "APPLIED"
        receipt = second_store.get(proposal.proposal_id).receipt
    finally:
        resume.set()
        result = await uploading

    assert result["success"], result
    assert second_store.get(proposal.proposal_id).status == "APPLIED"
    assert result["data"] == receipt == second_store.get(proposal.proposal_id).receipt
    assert len(client.posts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("snap", [True, False])
async def test_create_blocks_collapsed_edges_after_snapping_or_rounding(
    monkeypatch, snap
):
    async def nearby(*args):
        return [], {12: {"lat": 40, "lon": 50, "version": 3}} if snap else {}

    async def limits(client):
        return 2000, 10000

    client = FakeClient(
        {
            "/node/12": FakeResponse(
                text='<osm><node id="12" lat="40" lon="50" version="3"/></osm>'
            )
        }
    )
    monkeypatch.setattr(track_tools, "_nearby_highways", nearby)
    monkeypatch.setattr(track_tools, "_fetch_api_limits", limits)
    monkeypatch.setattr(track_tools, "get_authenticated_client", lambda: client)
    lon = "50.00004" if snap else "50.00000004"
    gpx = (
        '<gpx><trk><trkseg><trkpt lat="40" lon="50"/>'
        f'<trkpt lat="40" lon="{lon}"/></trkseg></trk></gpx>'
    )
    reply = await track_tools.preview_track_road_edit(
        action="create",
        gpx_xml=gpx,
        segment_id="trk-0-seg-0",
        tags={"highway": "path"},
        changeset_comment="Record surveyed path",
        changeset_source="survey",
    )
    assert not reply["success"]
    data = reply["data"]
    assert any("zero-length" in reason for reason in data["blocking_issues"])
    context = AcceptingContext(data["proposal_digest"])
    result = await track_tools.apply_osm_edit(
        data["proposal_id"], data["proposal_digest"], context
    )
    assert not result["success"] and context.message is None and not client.posts


@pytest.mark.asyncio
@pytest.mark.parametrize("duplicate_ref", [False, True])
async def test_saved_collapsed_road_is_blocked_before_confirmation(
    road_upload, duplicate_ref
):
    original, client = road_upload
    payload = original.payload
    if duplicate_ref:
        payload["create_ways"][0]["node_ids"] = [12, 12]
    else:
        payload["create_nodes"][1].update(lat=1.0, lon=2.00000004)
    legacy = track_tools._store_proposal(payload, verified_osm_uid=123)
    context = AcceptingContext(legacy.digest)
    result = await track_tools.apply_osm_edit(
        legacy.proposal_id, legacy.digest, context
    )
    assert not result["success"] and "zero-length" in result["blocking_issues"][0]
    assert context.message is None and not client.posts and not client.puts


def test_road_geometry_preserves_closed_loops_and_checks_inserted_nodes():
    payload = {
        "action": "update",
        "create_nodes": [{"id": -1, "lat": 40.0, "lon": 50.0001}],
        "modify_ways": [{"id": 7, "node_ids": [12, -1, 13, 12]}],
    }
    existing = {12: {"lat": 40.0, "lon": 50.0}, 13: {"lat": 40.01, "lon": 50.0}}
    assert not track_tools.road_geometry_issues(payload, existing)
    existing[12]["lon"] = 50.00010004
    assert "zero-length" in track_tools.road_geometry_issues(payload, existing)[0]


def supplied_changeset(
    source="survey", comment="Add road", uid=123, ref=77, state="true", extra=""
):
    return FakeResponse(
        text=f'<osm><changeset id="{ref}" uid="{uid}" open="{state}">'
        f'<tag k="source" v="{source}"/><tag k="comment" v="{comment}"/>'
        f"{extra}</changeset></osm>"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("development_alias", [True, False])
async def test_confirm_existing_changeset_and_recheck_before_upload(
    road_upload, development_alias
):
    proposal, client = road_upload
    client.get_responses["/changeset/77"] = supplied_changeset()
    context = AcceptingContext(proposal.digest)
    if development_alias:
        result = await track_tools.apply_track_road_edit(
            proposal.proposal_id, proposal.digest, True, context, changeset_id=77
        )
    else:
        result = await track_tools.apply_osm_edit(
            proposal.proposal_id, proposal.digest, context, changeset_id=77
        )
    assert result["success"], result
    assert "Existing changeset: 77" in context.message
    assert 'Proposal source: "survey"' in context.message
    assert 'Proposal comment: "Add road"' in context.message
    assert sum(url.endswith("/changeset/77") for url in client.gets) == 2
    assert len(client.posts) == 1 and not client.puts
    assert not result["data"]["changeset_closed"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changed",
    [
        {"source": "unreviewed source"},
        {"comment": "other work"},
        {"uid": 456},
        {"ref": 78},
        {"state": "false"},
        {"extra": '<tag k="source" v="survey"/>'},
    ],
)
async def test_incompatible_changeset_leaves_preview_unclaimed(road_upload, changed):
    proposal, client = road_upload
    client.get_responses["/changeset/77"] = supplied_changeset(**changed)
    context = AcceptingContext(proposal.digest)
    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context, changeset_id=77
    )
    assert not result["success"] and "omit changeset_id" in result["message"]
    assert not client.posts and not client.puts and context.message is None
    assert track_tools._get_proposal(proposal.proposal_id).status == "PREVIEWED"


@pytest.mark.asyncio
async def test_new_changeset_metadata_during_confirmation_prevents_upload(road_upload):
    proposal, client = road_upload
    client.get_responses["/changeset/77"] = supplied_changeset()

    class ChangingContext(AcceptingContext):
        async def elicit(self, message, schema):
            client.get_responses["/changeset/77"] = supplied_changeset(source="changed")
            return await super().elicit(message, schema)

    context = ChangingContext(proposal.digest)
    result = await track_tools.apply_osm_edit(
        proposal.proposal_id, proposal.digest, context, changeset_id=77
    )
    assert "Existing changeset: 77" in context.message
    assert not result["success"] and "source" in result["detail"]
    assert not client.posts and not client.puts
