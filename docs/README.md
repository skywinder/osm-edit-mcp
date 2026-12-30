# OSM Edit MCP: detailed guide

For the shortest installation path, see the [main README](../README.md).
This guide covers GPX examples, editing requirements, safety and development.

- [GPX workflow](#review-workflow), including a [credential-free example](#try-a-local-preview-without-oauth-or-valhalla)
- [OAuth and production](#oauth-and-production-use)
- [Client configuration](MCP_CLIENT_SETUP.md) and [Hermes](HERMES_SETUP.md)
- [Nearby search](NEARBY_SEARCH.md), [Valhalla](VALHALLA.md), and [troubleshooting](MCP_TROUBLESHOOTING.md)
- [Server lifecycle and Inspector](RUNNING_SERVER.md)

## Why this server

Use public place discovery without OAuth, or the separate review-first editing
workflow to inspect a selected survey before road geometry reaches OSM.

```text
local GPX → selected segment → current/proposed preview
          → exact digest confirmation → OSM changeset
```

The safe profile can:

- read OSM nodes, ways, relations, changesets, and small map areas;
- analyze GPX 1.0/1.1 locally without publishing the trace;
- select one continuous range by index, time, or endpoint coordinates;
- optionally compare it with local Valhalla map matching;
- suggest nearby `highway=*` ways without choosing one automatically;
- preview a new road or a selected contiguous chain of existing ways;
- expose current/proposed GeoJSON through an MCP `ui://` resource;
- apply one confirmed proposal atomically and return OSM links and versions;
- re-fetch a completed edit for later verification.

It does **not** upload GPS traces, infer crossings, delete roads, restructure
relations, copy geometry from restricted providers, or authorize a production
edit from natural-language consent alone.

## Read-only nearby discovery

**Available from version 0.2.2.** Set `OSM_TOOL_PROFILE=discovery` to expose only three client-neutral
tools: `resolve_location`, `search_nearby_places`, and `get_place_details`.

Use `search_nearby_places` for museums, parks, viewpoints, useful amenities and
exact OSM tag combinations. It searches nodes, ways and relations, returns stable
OSM links and explicitly **straight-line** distances, then deduplicates/sorts/limits
with `total`, `count` and `truncated`. Optional preferences explain why a place
ranks higher; unknown properties and opening hours remain explicit. No OAuth is
needed. The default `full` profile retains the editing workflow.

```json
{"lat":40.197784,"lon":44.51098,"radius_meters":1200,"categories":["museum","park","viewpoint"],"limit":15}
```

`find_nearby_amenities` remains compatible (including `radius` alias).
`search_osm_elements` now requires a bounded bbox or lat/lon/radius; unscoped global
regex scans are no longer allowed. See [nearby search documentation](NEARBY_SEARCH.md)
for categories, exact filters, distance caveats, migration examples and transport bounds.

## Quick start

### Read-only road inspection

To compare GPX tracks and inspect mapped roads, add this stdio server entry
and reconnect your MCP host. The first launch installs version 0.9.0 from PyPI.

```json
{
  "command": "uvx",
  "args": ["--from", "osm-edit-mcp==0.9.0", "osm-edit-mcp"],
  "env": {"OSM_TOOL_PROFILE": "road-inspection"}
}
```

Call `analyze_gpx_track`, then `create_track_selection`. Use
`suggest_track_road_candidates` with the selection ID to see each matching
way's ID, version, tags, distance metrics and GeoJSON LineString. The result
includes the provider endpoint, environment, available data timestamp and
attribution. Display that attribution beside the candidate geometry. The server
sends the search bounding box to Overpass, which serves a periodically updated
copy of the production map. The default instance is NextGIS. Set
`OSM_OVERPASS_URL` to use another instance.
Custom instances are identified in the result. Keep each range within 0.25
degrees of latitude and longitude and narrow it if more than 1,000 ways match.
Each ranked list is limited to 4,000 road coordinates and 128 KiB of candidate
data. Lower `limit` to review fewer ways if the result exceeds either bound.
OAuth is unnecessary.

Two additional tools are available. Use `compare_track_selections` for a local
overlay of GPX ranges and `match_track_selection` for optional loopback
Valhalla matching. The selection and comparison preview resources are local.
Editing tools, proposals and the edit prompt are unavailable in this profile,
including when the host sets `OSM_WRITE_PROFILE=expert`.

### Install the released package

Requirements:

- Python 3.10 or newer;
- [uv](https://docs.astral.sh/uv/);
- an MCP host that supports local stdio servers.

Recommended installation from [PyPI](https://pypi.org/project/osm-edit-mcp/):

```bash
uvx osm-edit-mcp
```

This command starts the stdio server and waits for an MCP client. For normal
use, put the same command in a JSON-based MCP host configuration:

```json
{
  "mcpServers": {
    "osm-edit": {
      "command": "uvx",
      "args": ["osm-edit-mcp"],
      "env": {
        "OSM_USE_DEV_API": "true",
        "OSM_WRITE_PROFILE": "safe"
      }
    }
  }
}
```

Restart the host, then call `get_server_info` or `get_edit_capabilities`.
The first `uvx` launch installs the released package in an isolated environment.
The development API is the default in this example; no OAuth credentials are
needed for read-only inspection.

For client configuration and source-checkout setup, see
[MCP client setup](MCP_CLIENT_SETUP.md). A real read-only protocol smoke
client is available at [examples/quick_start.py](../examples/quick_start.py).

### Agent-assisted setup

The client-neutral [setup skill](../skills/osm-edit-mcp-setup/SKILL.md) guides an
agent through discovery or editing setup, preserving existing configuration and
verifying the selected profile. Place discovery needs no OAuth. Editing setup
checks the live API target, account and permissions without authorizing an edit.
See [MCP client setup](MCP_CLIENT_SETUP.md) for the functional diagnostic
helper and [Hermes setup](HERMES_SETUP.md) for Hermes-specific commands.

Hosts that support prompts can guide a review without publishing anything.
Use `review_poi_edit` to distinguish a new object from an update,
`review_gpx_road_edit` to select a surveyed segment and target, or
`review_bus_route` to inspect one direction with `prepare_upload=false`.
The last option returns a public-data preview without an uploadable proposal ID.

## Reopen a saved proposal

Use the original full-profile server and proposal database. These MCP calls
read local state and work across restarts.

```text
list_edit_proposals(limit=10)
get_edit_proposal(proposal_id="<proposal_id>")
```

Check the account, API, source, operations, warnings, expiry and complete
digest. A node tag edit includes `tag_diff` with before and after values.
A null value means that the key is absent on that side. In a resource-capable
host, open `preview_uri` to see the same review with a map. The snapshot
can contain coordinates and source information. Keep it private. It does
not fetch current OSM versions or grant permission to publish.

| Status | Next action |
| --- | --- |
| `PREVIEWED`, `AWAITING_APPROVAL` | Resolve blockers first. Only request apply for the exact revision the user has reviewed and explicitly asked to publish. |
| `SUPERSEDED` | Follow `superseded_by` and review that proposal's own digest. |
| `EXPIRED`, `STALE`, `FAILED` | Inspect the current map and create a fresh preview when appropriate. Expired rows have no active preview URI. |
| `APPLYING` | Wait for the uploader. If it stopped, call `verify_osm_edit` on the original ID. |
| `RECONCILE_REQUIRED` | Check the linked changeset and call `verify_osm_edit` with the original account and API. Never repeat the upload. |
| `APPLIED` | Inspect the receipt and use `verify_osm_edit` to check the upload again. |

Verification reads the uploaded versions from OSM history, including the
version that deleted a point replaced by a polygon. Later edits may change
the current map. If a road or tag upload lost its response before the server
saved a usable mapping, inspect the original changeset manually. POI and
transit proposals can also use a dedicated changeset download for recovery.
If evidence conflicts, stop and review the changeset. A successful readback
proves the edit reached OSM. Check separately whether the changeset closed
after an interruption.

## Review workflow

Keep private tracks outside the repository. Set `OSM_TRACK_IMPORT_DIR` to a
directory you control, or provide inline GPX XML. Files are limited to 10 MiB
and 100,000 raw points; path traversal and symlink escapes are rejected.

### Try a local preview without OAuth or Valhalla

Use the default `full` tool profile with `OSM_WRITE_PROFILE=safe`; the
`discovery`-only profile does not expose GPX tools. The calls below are MCP tool
calls, not shell commands. This synthetic track is only a connectivity example,
not survey evidence for a real OSM edit.

Call `analyze_gpx_track` with these JSON arguments:

```json
{"gpx_xml":"<gpx version=\"1.1\" xmlns=\"http://www.topografix.com/GPX/1/1\"><trk><trkseg><trkpt lat=\"40.1810\" lon=\"44.5130\"/><trkpt lat=\"40.1811\" lon=\"44.5131\"/><trkpt lat=\"40.1812\" lon=\"44.5132\"/></trkseg></trk></gpx>"}
```

Copy `data.track_id` from the result, then call `create_track_selection` in the
same server session, replacing the placeholder:

```json
{"track_id":"<returned track_id>","segment_id":"trk-0-seg-0","start_point_index":0,"end_point_index":2}
```

Read the returned `data.preview_uri` with the MCP client's `resources/read`, or
inspect the returned `data.geojson` if the host cannot display the resource.
Stop here: this previews the selected track, **not an OSM road-edit diff**. It
needs no OSM credentials, Valhalla service, or OSM API request. A road-edit
proposal in step 4 requires OAuth. The default apply workflow opens one final confirmation.

### 1. Analyze the track

```text
analyze_gpx_track(gpx_path="survey.gpx")
```

The result identifies stable track/segment IDs, bounds, distance, timestamps,
and discontinuities. Separate GPX segments are never joined implicitly.

### 2. Select only the surveyed section

```text
create_track_selection(
  track_id="<track_id>",
  segment_id="trk-0-seg-0",
  start_point_index=1240,
  end_point_index=1395
)
```

Timestamp and endpoint-coordinate selection are also supported. Review the
returned `preview_uri` or its GeoJSON fallback.

For several surveys of the same road, analyze each GPX and select each range
independently, then compare them:

```text
compare_track_selections(
  selection_ids=["<selection_1>", "<selection_2>", "<selection_3>"],
  excluded_selection_ids=["<selection_3>"]
)
```

MCP Apps hosts can display the comparison directly in the tool response. In
other resource-capable clients, open the returned `preview_uri` for the same
interactive view. Use **Visible traces** to hide or show individual lines.
The labels show the inclusion decisions passed to the tool. To change a
decision, call the comparison again with the revised `excluded_selection_ids`.

![Three synthetic traces, with an excluded detour drawn as a dashed line](images/trace-overlay.png)

[View the same comparison with the detour hidden](images/trace-overlay-hidden.png).

The overlay shows every selected point. Excluded ranges stay visible as dashed
lines. Each range retains its track ID, source, segment and original point indexes.
For each pair, the tool measures distances to the other full line in both
directions. It samples the original vertices and fills gaps at intervals of at
most 20 metres. The reported mean weights legs by length and each direction
equally. The maximum is the largest sampled distance. A shorter survey or a
detour can both increase disagreement. Review the overlay before excluding a
range. Exclusions are manual and keep the pairwise measurements visible.

Compare 2–10 ranges with up to 1,500 total points. If the tool asks for a
smaller comparison, crop the selections to the same stretch or compare fewer
traces. The server keeps the most recent 32 comparison previews in memory.
After eviction, compare the selections again. After a restart, analyze and
select them again. Road previews still take one explicitly chosen selection.

### 3. Compare with current OSM

Find candidates directly, including when Valhalla is not installed:

```text
suggest_track_road_candidates(selection_id="<selection_id>")
```

Optionally, with a local Valhalla service configured:

```text
match_track_selection(selection_id="<selection_id>", costing="auto")
```

Valhalla output is diagnostic only. Candidate discovery never selects the target
way on the mapper's behalf.

`match_track_selection` is optional and needs a **separate local Valhalla
service with routing tiles**. `uvx osm-edit-mcp` does not install it. If it is
unavailable, skip matching and continue with candidate discovery. See
[local Valhalla setup and diagnostics](VALHALLA.md).

Use [road inspection](#read-only-road-inspection) to compare a GPX selection
with production road geometry. In the `full` profile, candidate searches,
previews and edits all use the configured editing API. Development and
production have independent roads, object IDs and versions. Repeat candidate
selection on the intended editing server before creating a proposal.

The multi-trace comparison above supports manual exclusions. Generated consensus
geometry and automated outlier classification remain open in [#10](https://github.com/skywinder/osm-edit-mcp/issues/10).

### 4. Build a non-writing preview

Track analysis, segment selection, and the selection preview work without OAuth.
`preview_track_road_edit` still requires an authenticated OSM identity because
the proposal is bound to that exact account and API target, even though this
step does not write to OSM.

For a new road:

```text
preview_track_road_edit(
  selection_id="<selection_id>",
  action="create",
  tags={"highway":"residential"},
  changeset_comment="Add surveyed residential road",
  changeset_source="survey",
  evidence_kind="survey_gpx"
)
```

For an existing contiguous chain:

```text
preview_track_road_edit(
  selection_id="<selection_id>",
  action="update",
  target_way_ids=[123456, 123457],
  changeset_comment="Realign road from local survey",
  changeset_source="survey",
  evidence_kind="survey_gpx"
)
```

Review the current/proposed GeoJSON, exact operations and tags, preserved nodes,
endpoint connections, warnings, blocking issues, API target, expiry, and
`proposal_digest`. The preview blocks consecutive references to the same
node and segments whose endpoints coincide after snapping or rounding to
OSM precision. Inspect the selected points and connections before preparing
a new preview. A closed loop can still reuse its first node at the end.

### 5. Confirm and apply

`apply_osm_edit` accepts the exact proposal ID and digest. Once the user asks to
publish that reviewed proposal, call it immediately without asking another chat
question. In production, the tool displays the single final MCP-host elicitation
for that digest. Apply then checks the live OSM account, `write_api` permission,
referenced versions, and affected highways before one transactional upload.

By default, apply opens a new changeset. Only road and node tag edits can
reuse a supplied `changeset_id`. It must be open, belong to the reviewed
account and have the exact proposed `source` and `comment`. The host form
identifies the selected changeset, and the server checks the metadata again
before upload. The caller remains responsible for closing a reused changeset.

The server records `APPLIED` after it matches every approved operation to its
entry in OSM's upload response and reads back that exact element version.
The receipt distinguishes deleted nodes from nodes OSM kept under `if-unused`.
An empty or incomplete response, a failed readback or an uncertain upload
leaves the proposal in `RECONCILE_REQUIRED`. Inspect the linked changeset
before taking further action. Repeating the apply call cannot send it again.

On development, `OSM_REQUIRE_HOST_CONFIRMATION=false` can disable the form
for road and node tag edits through `apply_osm_edit`. The preview reports
`confirmation_required`. POI creation, transit and production still require
the form. The development-only `apply_track_road_edit` also retains its form.

### 6. Verify

```text
verify_osm_edit(proposal_id="<proposal_id>")
list_edit_proposals(status="APPLIED")
```

## Safety model

The normal `safe` profile enforces:

1. Exact, expiring proposals stored in a local SQLite state machine.
2. Atomic proposal claims that block concurrent or repeated upload.
3. API-target, account, permission, OSM-version, and content binding.
4. MCP elicitation bound to the proposal SHA-256 for production.
5. One transactional `osmChange` upload for creates and modifications.
6. Durable receipts and explicit reconciliation after ambiguous failures.
7. No registration of raw direct-write or natural-language write tools.

Raw write tools are available only in the explicit `expert` profile while
targeting the OSM development API.

GPX accuracy is not ground truth. Review every proposal against independent,
permitted evidence and local knowledge. Follow OpenStreetMap's mapping,
licensing, import, and automated-edit policies; systematic edits may require
community discussion even when this software requires per-proposal review.

## OAuth and production use

Road-edit preview binds a proposal to the verified OSM account and API target.
Apply rechecks the account, permissions and map versions before a confirmed upload.

Follow [editing authentication](MCP_CLIENT_SETUP.md#editing-authentication)
for separate development/production OAuth apps, private configuration files,
the packaged OAuth command, keyring storage and live identity checks.
Do not overwrite an existing private configuration or send secrets/callbacks
through chat. The package does not implicitly load a copied `.env`.

Complete an explicitly authorized development edit and verify the MCP host's
confirmation support before configuring production. Production is not a shortcut
for an empty development-map result.

## Main tools

Inspection:

- `get_server_info`
- `get_edit_capabilities`
- `inspect_map_context`
- read/search/validation tools for OSM elements and tags

Review and editing:

- `analyze_gpx_track`
- `create_track_selection`
- `compare_track_selections`
- `match_track_selection`
- `suggest_track_road_candidates`
- `preview_track_road_edit`
- `preview_node_create`
- `preview_poi_polygon_create`
- `review_poi_polygon_duplicates`
- `review_node_create_duplicates`
- `preview_node_tag_edit`
- `apply_osm_edit`
- `list_edit_proposals`
- `get_edit_proposal`
- `verify_osm_edit`

Guided prompts

- `review_gpx_road_edit(gpx_path, edit_goal)`
- `review_poi_edit(location, edit_goal, evidence)`
- `review_bus_route(route, direction, evidence)`

## Development

For directory capability checks and the owner-update gate, see
[LobeHub listing maintenance](LOBEHUB.md).

From an existing source checkout:

```bash
uv sync --locked --extra dev
uv run --locked --extra dev pytest
uv run --locked --extra dev pytest --cov=src/osm_edit_mcp --cov-report=term-missing
```

Unit tests mock the network and force the development API at import time.
Development-API acceptance is separate and opt-in; it must never point at
production.

More documentation:

- [Quick start](quick-start-guide.md)
- [MCP client setup](MCP_CLIENT_SETUP.md)
- [Safe usage examples](mcp-usage-examples.md)
- [Troubleshooting](MCP_TROUBLESHOOTING.md)
- [Security policy](../SECURITY.md)
- [Contributing](../CONTRIBUTING.md)

## License

MIT. OpenStreetMap edits are also subject to the OSM contributor terms,
community guidelines, and source-licensing requirements.

## Mapping references

- [OSM tagging guide](osm-tagging-guide.md)
- [Tag validation guide](tag-validation-and-checking.md)
- [Natural-language parsing guide](natural-language-processing-guide.md)
- [OpenStreetMap Map Features](https://wiki.openstreetmap.org/wiki/Map_features)
- [Taginfo](https://taginfo.openstreetmap.org/)
- [OSM API 0.6](https://wiki.openstreetmap.org/wiki/API_v0.6)

Natural-language parsing suggests structured intent and tags. In the `safe`
profile it cannot select an ambiguous target, register raw write tools, or
replace the exact preview and digest-confirmation workflow.
