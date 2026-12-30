# OSM Edit MCP use cases and examples

These examples show what to ask an assistant connected to OSM Edit MCP, which tools it calls, and what comes back. JSON blocks show tool arguments or excerpts from real responses. Replace values in angle brackets with values from the preceding tool response. Numeric IDs in edit examples are illustrative.

| Goal | Example |
| --- | --- |
| Find places and check addresses and opening hours | [Nearby search](#nearby) |
| Inspect an object's tags, geometry, and history | [Map inspection](#inspect) |
| Prepare a point, polygon, or tag change | [POI edits](#poi) |
| Analyze GPX tracks, compare trips, and prepare road geometry | [GPX and roads](#gpx) |
| Build a bus route direction, review a return trip, or update a line | [Bus routes](#bus) |
| Publish and verify a reviewed edit | [Publication](#publish) |

Use `OSM_TOOL_PROFILE=discovery` for nearby search. The `road-inspection` and `full` profiles support GPX analysis and road candidates. The other examples use `full` with `OSM_WRITE_PROFILE=safe` for edits. Call `tools/list` to see the tools on your connection and `get_edit_capabilities` in `full` to check the editing API and capabilities. Development and production have separate maps and object IDs. Preparing an uploadable proposal requires OAuth with `write_api`. [Configure the client and OAuth](MCP_CLIENT_SETUP.md)

<a id="nearby"></a>

## Find places near a landmark

> Find museums and parks within 1 km of Matenadaran in Yerevan. Show distances and OSM links.

1. `resolve_location` finds the landmark. If several results fit, confirm which one the user means.

   ```json
   {"query":"Матенадаран, Ереван","language":"ru","countrycodes":["am"],"limit":3}
   ```

   Excerpt from a verified tool response:

   ```json
   {
     "success": true,
     "data": {
       "count": 1,
       "ambiguous": false,
       "candidates": [{
         "place_ref": "osm:relation:20960090",
         "location": {"lat":40.1924614,"lon":44.5222091},
         "osm_url": "https://www.openstreetmap.org/relation/20960090"
       }]
     }
   }
   ```

2. `search_nearby_places` takes the landmark's coordinates and the requested categories.

   ```json
   {"lat":40.1924614,"lon":44.5222091,"radius_meters":1000,"categories":["museum","park"],"language":"ru","limit":5}
   ```

   This verified response from NextGIS Overpass shows the first three of five returned objects. `total` counts all matches before applying `limit`.

   ```json
   {
     "success": true,
     "data": {
       "total": 51,
       "count": 5,
       "truncated": true,
       "distance_type": "straight-line",
       "data_timestamp": "2026-12-11T09:46:21Z",
       "places": [
         {
           "name": "Матенадаран",
           "place_ref": "osm:relation:20960090",
           "osm_url": "https://www.openstreetmap.org/relation/20960090",
           "distance_meters": 43.666,
           "open_status": "open"
         },
         {
           "name": null,
           "place_ref": "osm:way:56071069",
           "osm_url": "https://www.openstreetmap.org/way/56071069",
           "distance_meters": 205.617,
           "open_status": "unknown"
         },
         {
           "name": null,
           "place_ref": "osm:way:56071056",
           "osm_url": "https://www.openstreetmap.org/way/56071056",
           "distance_meters": 217.717,
           "open_status": "unknown"
         }
       ]
     }
   }
   ```

3. `get_place_details` takes the selected result's `place_ref`. To look up the landmark itself, pass `{"place_ref":"osm:relation:20960090","language":"ru"}`.

   This excerpt comes from the same Overpass instance. `distance_meters` is `null` because the request supplies no origin.

   ```json
   {
     "success": true,
     "data": {
       "data_timestamp": "2026-12-11T09:46:21Z",
       "place": {
         "name": "Матенадаран",
         "place_ref": "osm:relation:20960090",
         "osm_url": "https://www.openstreetmap.org/relation/20960090",
         "location": {
           "lat": 40.1923196,
           "lon": 44.5217297
         },
         "location_source": "overpass_bbox_center",
         "distance_meters": null,
         "opening_hours": "Tu-Sa 10:00-17:50; Su-Mo off",
         "open_status": "open"
       }
     }
   }
   ```

For a request such as “Find open cafés, preferably with Wi-Fi,” use `categories=["cafe"]`, `open_now=true`, and `preferred_tags={"internet_access":"wlan"}`. If Wi-Fi is required, put the tag in `tag_filters`. Distances are straight-line estimates, and opening status comes from the schedule recorded in OSM. `open_now=true` excludes places whose opening hours are unknown. `upstream_timeout` means the data provider failed to respond in time. [Nearby search options and examples](NEARBY_SEARCH.md)

### What Overpass does

Overpass is a read-only OpenStreetMap API that selects map objects by area, proximity, and tags. This MCP server uses it for nearby search and place details. During an Overpass outage, `resolve_location` can still look up addresses and landmarks through Nominatim. In the `full` profile, use `get_osm_node`, `get_osm_way`, or `get_osm_relation` to read an object with a known ID from the appropriate map. [OpenStreetMap data access APIs](https://wiki.openstreetmap.org/wiki/Databases_and_data_access_APIs)

Both examples above were verified through NextGIS, the default Overpass provider. For a client running an older release, set `OSM_OVERPASS_URL=https://overpass.nextgis.com/api/interpreter` and reconnect. Use `data_timestamp` to check how current the OSM snapshot is, and follow the instance operator's usage policy. [Configure discovery providers](NEARBY_SEARCH.md#failures-and-provider-configuration) · [Update Hermes](HERMES_SETUP.md#update-the-overpass-provider) · [Public Overpass instances](https://wiki.openstreetmap.org/wiki/Overpass_API#Public_Overpass_API_instances)

<a id="inspect"></a>

## Inspect existing map data

> Show the roads near Matenadaran. Include each road's OSM ID, version, and main tags.

`inspect_map_context` reads a small bounding box and returns IDs, versions, tags, and GeoJSON. The `bbox` coordinates are ordered west, south, east, north.

```json
{"bbox":"44.5210,40.1918,44.5230,40.1930","highway_only":true,"max_elements":500}
```

| Goal | Tools |
| --- | --- |
| Find an object by its local name | Call `search_osm_elements` with `query` and either `bbox` or `lat`, `lon`, and `radius_meters` |
| Read a specific object | Use `get_osm_node`, `get_osm_way`, or `get_osm_relation`. On production, for example, pass `{"relation_id":20960090}` to `get_osm_relation` |
| Inspect a changeset | Call `get_changeset` by ID, or use `get_changeset_history` to list changesets with an optional `user_id` filter |
| Export or summarize a map area | Use `get_osm_elements_in_area`, `export_osm_data` with `bbox` and `format` (`json`, `xml`, or `geojson`), or `get_osm_statistics`. The GeoJSON export includes object geometry and flags incomplete features. Use `inspect_map_context` for a compact inspection with versions and tags |
| Parse a request and validate draft tags | `parse_natural_language_osm_request` extracts intent and attributes from `request`. `validate_coordinates` checks coordinates, and `validate_osm_data` reports issues in the supplied data |

<a id="poi"></a>

## Prepare a point of interest edit

### Add a verified detail to an existing café

> I visited this café and they serve juice. Prepare the tag change and show me the diff before publishing.

Use `get_osm_node` to read the exact object, its tags, and its current version. Pass the version to `preview_node_tag_edit`:

```json
{
  "node_id": 123456789,
  "expected_version": 3,
  "tag_changes": {"drink:juice":"yes"},
  "changeset_comment": "Record juice availability at the cafe",
  "changeset_source": "Mapper's on-site observation"
}
```

Compare the current and proposed tags. `drink:juice=yes` records that juice is available. A `null` value in `tag_changes` explicitly removes that key. [Review tag edits on existing nodes](reviewed-node-tag-edits.md)

### Map a new place or convert a point to an area

> There's new bicycle parking here. I recorded the coordinates on site. Check for an existing object and show me a preview.

`preview_node_create` takes `latitude`, `longitude`, `tags={"amenity":"bicycle_parking"}`, `changeset_comment`, and `changeset_source`. The response shows the proposed point and potential duplicates with IDs, versions, and reasons. If the evidence shows a candidate is a different object, use `review_node_create_duplicates` with a `distinct_object` decision, its reason, and the evidence source. The review returns a new proposal ID and digest. [Create POI nodes and review duplicates](reviewed-node-creation.md)

> I surveyed the four corners of a volleyball court. Preview its outline in OSM.

Pass four corners in boundary order to `preview_poi_polygon_create`. Each corner takes `latitude` and `longitude`. Include verified tags such as `{"leisure":"pitch","sport":"volleyball","surface":"sand"}`. The server returns GeoJSON and proposes a closed OSM way carrying those tags. To convert an existing isolated point, pass `replace_node_id` and `expected_node_version`. The preview shows the point's removal and transfer of its tags to the area. Use `review_poi_polygon_duplicates` to review potential duplicates. [Four-sided POIs and a development example](reviewed-poi-polygons.md)

<a id="gpx"></a>

## Analyze GPX tracks and prepare a road edit

> Here are GPX tracks from two trips. Show where they diverge and which OSM roads they follow. Prepare an edit for the continuous section I surveyed.

1. `analyze_gpx_track` accepts `gpx_path` relative to the configured import directory or inline `gpx_xml`. Use these three synthetic points to try the local preview:

   ```json
   {"gpx_xml":"<gpx version=\"1.1\" xmlns=\"http://www.topografix.com/GPX/1/1\"><trk><trkseg><trkpt lat=\"40.1810\" lon=\"44.5130\"/><trkpt lat=\"40.1811\" lon=\"44.5131\"/><trkpt lat=\"40.1812\" lon=\"44.5132\"/></trkseg></trk></gpx>"}
   ```

2. Copy `data.track_id` and the selected `segment_id` from the response, then call `create_track_selection` in the same session.

   ```json
   {"track_id":"<track_id>","segment_id":"trk-0-seg-0","start_point_index":0,"end_point_index":2}
   ```

   In the verified response, `data.point_count` is 3 and `data.geojson` contains one `LineString`. Open the map at `data.preview_uri` and use `data.selection_id` for later calls. These two steps run locally without OAuth, OSM API requests, or Valhalla.
3. For two surveyed trips, create a selection for each and pass both IDs to `compare_track_selections`. `suggest_track_road_candidates` returns nearby roads and possible chains of ways. If you have local Valhalla, `match_track_selection` can help diagnose alignment with the routing graph.
4. `preview_track_road_edit` accepts `selection_id`, `changeset_comment`, `changeset_source`, and `evidence_kind="survey_gpx"` for a field recording. For a surveyed new road, set `action="create"` and supply verified tags. To realign an existing road, set `action="update"` and supply ordered `target_way_ids`. Review the current and proposed geometry, connections, crossings, and protected nodes. Use a surveyed track for publication. [Road edit examples](mcp-usage-examples.md)

<a id="bus"></a>

## Build or update a bus route

> I recorded a trip on bus 1. Match the track to roads and stops. Show this direction on a map and flag uncertain sections.

1. `suggest_bus_route_ways` accepts a GPX `selection_id`. For surveyed turns and stops, pass ordered `points` with `input_kind="waypoints"`. Check gaps, alternatives, and partially traversed ways against `matched_geojson`.
2. `find_bus_route_stops` looks near known stop coordinates. `suggest_bus_route_stops` finds candidates along the directed track and flags opposite-side platforms and ambiguous matches. Verify the stops and their order against your observations.
3. `preview_bus_route` builds one PTv2 direction from verified roads and stops. Use IDs from the same map. Leave `prepare_upload=false` for a map preview.

   ```json
   {
     "ref": "1",
     "from_name": "Улица Гагарина",
     "to_name": "Южный терминал",
     "way_ids": [101, 102],
     "stop_ids": [201, 202],
     "source": "Mapper's own ride and stop observations",
     "source_basis": "survey",
     "prepare_upload": false
   }
   ```

4. If the bus turns partway along a simple road with no parent relations, `preview_bus_way_split` prepares a separate proposal to split the road at an existing interior node. After publishing and verifying the split, use the resulting IDs in a fresh route preview. [Bus route walkthrough](bus-routes.md)

For a platform mapped as a way or multipolygon, use typed `stop_members`. Check `tools/list` for availability on your connection. [Map platform areas and stop areas](bus-routes.md#use-mapped-platform-lines-and-areas)

| Example request | Tool and result |
| --- | --- |
| “Compare the stops on the outward and return trips.” | `review_bus_return_trip` takes `outward_stop_ids` and the `data` from `suggest_bus_route_ways` for a separately surveyed return trip as `return_match`. Supply `outward_match` to compare roads and junctions as well. The result shows candidate stop pairs |
| “The bus now takes a different street. Show what would change.” | `preview_bus_route_update` takes the existing `relation_id`, evidence source, and replacement `way_ids` or `stop_ids` in travel order. Review the before-and-after members and tags. The update keeps the existing relation ID |
| “Group these two verified directions into one line.” | `preview_bus_route_master` takes `route_relation_ids` and a source confirming they belong to the same line. Review termini, tags, and any existing route masters |
| “Group the boarding objects at this stop.” | `preview_bus_stop_area` reviews a stop area from surveyed `stop_members`. Pass `relation_id` to update an existing stop area |
| “Update the directions in the existing route master.” | `preview_bus_route_master_update` reviews changes to tags and the ordered list of directions for an existing master relation |

<a id="publish"></a>

## Publish and verify a reviewed proposal

> Publish the reviewed proposal and send me the changeset link.

1. Check the preview's API, account, source, exact operations, warnings, and expiration. For a route, repeat the preview with `prepare_upload=true` and a verified `source_basis` to get an uploadable proposal.
2. When the user explicitly asks to publish that proposal, call `apply_osm_edit` with the exact ID and digest from the latest preview.

   ```json
   {"proposal_id":"<proposal_id>","proposal_digest":"<full digest from preview>"}
   ```

   In production, the MCP client prompts for final confirmation of that digest. POI creation, polygon creation, and bus edits require confirmation in development too.
3. `verify_osm_edit` takes the same `proposal_id` and compares the uploaded objects with the proposal. Look for the changeset link, object IDs, and versions in the publication result. If the status is `RECONCILE_REQUIRED`, verify the original proposal and inspect the original changeset. Never repeat an uncertain upload.

`list_edit_proposals` returns stored proposals and their statuses. Open `preview_uri` or call `get_edit_proposal` for the saved operations and next steps. [Preview, publish, and verify a proposal](mcp-usage-examples.md)

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL.
