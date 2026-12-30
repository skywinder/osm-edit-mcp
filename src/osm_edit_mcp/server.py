"""Compatibility facade and entry point for the OSM Edit MCP server.

The implementation is split by responsibility across focused modules. Public
imports from `osm_edit_mcp.server` remain available for existing MCP clients,
the FastAPI wrapper, scripts, and third-party callers.
"""

import sys

from .app import app, mcp
from .config import USER_AGENT, OSMConfig, config, logger, setup_logging
from .edit_tools import (
    get_edit_capabilities,
    get_edit_proposal,
    inspect_map_context,
    list_edit_proposals,
    verify_osm_edit,
)
from .http_client import (
    PUBLIC_API_TIMEOUT,
    describe_exception,
    get_authenticated_client,
    get_public_client,
    overpass_literal,
)
from .natural_language import (
    ACTION_MAPPINGS,
    BUSINESS_TYPES,
    FEATURE_MAPPINGS,
    OPENING_HOURS_PATTERNS,
    extract_action_from_text,
    map_business_type_to_tags,
    map_features_to_tags,
    parse_address_components,
    parse_natural_language_request,
    parse_opening_hours,
)
from .node_tools import preview_node_create, review_node_create_duplicates
from .polygon_tools import preview_poi_polygon_create, review_poi_polygon_duplicates
from .prompts import review_bus_route, review_gpx_road_edit, review_poi_edit
from .read_tools import (
    check_authentication,
    export_osm_data,
    find_nearby_amenities,
    get_changeset,
    get_changeset_history,
    get_osm_elements_in_area,
    get_osm_node,
    get_osm_relation,
    get_osm_statistics,
    get_osm_way,
    get_place_details,
    get_place_info,
    get_server_info,
    parse_natural_language_osm_request,
    resolve_location,
    search_nearby_places,
    search_osm_elements,
    smart_geocode,
    validate_coordinates,
    validate_osm_data,
)
from .token_store import get_current_user_info, load_oauth_token
from .track_tools import (
    analyze_gpx_track,
    apply_osm_edit,
    apply_track_road_edit,
    compare_track_selections,
    create_track_selection,
    match_track_selection,
    preview_node_tag_edit,
    preview_track_road_edit,
    suggest_track_road_candidates,
)
from .transit_corridor import suggest_bus_route_stops
from .transit_master import preview_bus_route_master, preview_bus_route_master_update
from .transit_match import suggest_bus_route_ways
from .transit_return import review_bus_return_trip
from .transit_split import preview_bus_way_split
from .transit_stop_area import preview_bus_stop_area
from .transit_tools import (
    find_bus_route_stops,
    preview_bus_route,
    preview_bus_route_update,
)
from .write_tools import (
    bulk_create_places,
    close_changeset,
    create_changeset,
    create_osm_node,
    create_osm_relation,
    create_osm_way,
    create_place_from_description,
    delete_osm_node,
    delete_osm_relation,
    delete_osm_way,
    delete_place_from_description,
    find_and_update_place,
    update_osm_node,
    update_osm_relation,
    update_osm_way,
)
from .xml_models import build_tags_xml, parse_osm_xml

# Retained for callers that imported the legacy placeholder.
osm_client = None


def main() -> None:
    """Run the MCP server or an explicit local setup command."""
    args = sys.argv[1:]
    if args and args[0] == "auth":
        from .oauth_cli import run as run_auth

        run_auth(args[1:])
        return
    if args:
        from .cli import run

        run(args)
        return
    setup_logging()
    logger.info("Starting OSM Edit MCP Server...")
    logger.info("Python version: %s", sys.version)
    logger.info("Server version: %s", config.mcp_server_version)
    logger.info("Tool profile: %s", config.osm_tool_profile)

    try:
        mcp.run()
    except KeyboardInterrupt:
        logger.info("Server stopped by user")
    except Exception as exc:
        logger.error("Server error: %s", exc)
        raise SystemExit(1) from exc


__all__ = [
    "ACTION_MAPPINGS",
    "BUSINESS_TYPES",
    "FEATURE_MAPPINGS",
    "OPENING_HOURS_PATTERNS",
    "OSMConfig",
    "PUBLIC_API_TIMEOUT",
    "USER_AGENT",
    "app",
    "analyze_gpx_track",
    "compare_track_selections",
    "apply_osm_edit",
    "find_bus_route_stops",
    "preview_bus_route",
    "preview_bus_route_update",
    "preview_bus_route_master",
    "preview_bus_route_master_update",
    "preview_bus_stop_area",
    "preview_bus_way_split",
    "suggest_bus_route_ways",
    "suggest_bus_route_stops",
    "review_bus_return_trip",
    "apply_track_road_edit",
    "build_tags_xml",
    "bulk_create_places",
    "check_authentication",
    "close_changeset",
    "config",
    "create_changeset",
    "create_track_selection",
    "create_osm_node",
    "create_osm_relation",
    "create_osm_way",
    "create_place_from_description",
    "delete_osm_node",
    "delete_osm_relation",
    "delete_osm_way",
    "delete_place_from_description",
    "describe_exception",
    "export_osm_data",
    "extract_action_from_text",
    "find_and_update_place",
    "find_nearby_amenities",
    "get_authenticated_client",
    "get_changeset",
    "get_changeset_history",
    "get_current_user_info",
    "get_edit_capabilities",
    "get_edit_proposal",
    "get_osm_elements_in_area",
    "get_osm_node",
    "get_osm_relation",
    "get_osm_statistics",
    "get_osm_way",
    "get_place_info",
    "get_place_details",
    "resolve_location",
    "get_public_client",
    "get_server_info",
    "load_oauth_token",
    "inspect_map_context",
    "list_edit_proposals",
    "logger",
    "main",
    "map_business_type_to_tags",
    "map_features_to_tags",
    "match_track_selection",
    "mcp",
    "osm_client",
    "overpass_literal",
    "parse_address_components",
    "parse_natural_language_osm_request",
    "parse_natural_language_request",
    "parse_opening_hours",
    "parse_osm_xml",
    "preview_node_tag_edit",
    "preview_node_create",
    "preview_poi_polygon_create",
    "review_poi_polygon_duplicates",
    "review_node_create_duplicates",
    "preview_track_road_edit",
    "review_bus_route",
    "review_gpx_road_edit",
    "review_poi_edit",
    "search_nearby_places",
    "search_osm_elements",
    "setup_logging",
    "smart_geocode",
    "suggest_track_road_candidates",
    "update_osm_node",
    "update_osm_relation",
    "update_osm_way",
    "validate_coordinates",
    "validate_osm_data",
    "verify_osm_edit",
]


if __name__ == "__main__":
    main()
