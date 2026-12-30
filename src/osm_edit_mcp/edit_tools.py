"""Safe discovery, capability and audit tools for the edit workflow."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from defusedxml.ElementTree import fromstring as parse_xml
from mcp.types import ToolAnnotations

from ._version import __version__
from .app import DISCOVERY_TOOLS, ROAD_INSPECTION_TOOLS, mcp, profile_tool
from .auth import _token_is_expired, authentication_hint, verify_write_identity
from .config import config
from .http_client import (
    describe_exception,
    get_authenticated_client,
    get_public_client,
)
from .proposal_review import (
    POI_CREATE_ACTIONS,
    overview,
    requires_host_confirmation,
    review_details,
)
from .proposal_store import TRANSIT_ACTIONS, StoredProposal, canonical_digest
from .road_verification import verify_stored_upload
from .token_store import load_oauth_token
from .track_tools import _PROPOSAL_STORE
from .valhalla import status as valhalla_status

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)


def _parse_bbox(bbox: str) -> tuple[float, float, float, float]:
    try:
        min_lon, min_lat, max_lon, max_lat = [
            float(value.strip()) for value in bbox.split(",")
        ]
    except (TypeError, ValueError) as exc:
        raise ValueError("bbox must be min_lon,min_lat,max_lon,max_lat") from exc
    if not (-180 <= min_lon < max_lon <= 180):
        raise ValueError("bbox longitude range is invalid")
    if not (-90 <= min_lat < max_lat <= 90):
        raise ValueError("bbox latitude range is invalid")
    if (max_lon - min_lon) * (max_lat - min_lat) > 0.25:
        raise ValueError("bbox is too large for the OSM map API")
    return min_lon, min_lat, max_lon, max_lat


def _tags(element: Any) -> Dict[str, str]:
    return {
        child.get("k", ""): child.get("v", "")
        for child in element.findall("tag")
        if child.get("k")
    }


def _host_supports_form() -> bool | None:
    try:
        params = mcp.get_context().session.client_params
    except ValueError:
        return None
    if params is None:
        return None
    elicitation = params.capabilities.elicitation
    return elicitation is not None and (
        elicitation.form is not None or elicitation.url is None
    )


def _is_timestamp(value: Any) -> bool:
    if type(value) in (int, float):
        return True
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


@profile_tool(annotations=READ_ONLY)
async def get_edit_capabilities() -> Dict[str, Any]:
    """Report the active profile, authentication, confirmation policy and next steps.

    Public search providers are checked for configuration only. Valhalla is
    optional. A verified write identity alone does not authorize publication.
    """
    profile = config.osm_tool_profile
    discovery = profile != "road-inspection"
    providers, next_steps = config.provider_checks()
    providers_valid = not next_steps
    valhalla = (
        {"status": "not_used"} if profile == "discovery" else await valhalla_status()
    )
    common = {
        "version": __version__,
        "tool_profile": profile,
        "discovery_tools": sorted(DISCOVERY_TOOLS) if discovery else [],
        "track_tools": sorted(ROAD_INSPECTION_TOOLS) if profile != "discovery" else [],
        "providers": providers,
        "provider_check": "configuration_only",
        "next_steps": next_steps,
        "valhalla": valhalla,
        "valhalla_required": False,
        "raw_write_tools_registered": config.direct_write_tools_enabled,
    }
    gpx_limits = {
        "gpx_bytes": config.osm_track_max_file_bytes,
        "gpx_raw_points": config.osm_track_max_points,
    }
    if profile != "full":
        if profile == "discovery":
            next_steps.append(
                "Use resolve_location or search_nearby_places. OAuth is unnecessary."
            )
        else:
            next_steps.append(
                "Start with analyze_gpx_track. This profile cannot publish edits."
            )
            if not valhalla.get("available"):
                next_steps.append(
                    "Start local Valhalla only if you need match_track_selection."
                )
        return {
            "success": True,
            "data": {
                **common,
                "checks_passed": providers_valid,
                "environment": "read-only",
                "api_target": None,
                "web_target": None,
                "write_profile": "disabled",
                "authentication": {
                    "status": "not_required",
                    "token_state": "not_checked",
                },
                "production_confirmation": {
                    "required": False,
                    "host_form_supported": None,
                },
                "safe_write_tools": [],
                "bus_route_tools": [],
                "proposal_tools": [],
                "prompts": [],
                "limits": {} if profile == "discovery" else gpx_limits,
            },
        }
    try:
        async with get_authenticated_client() as client:
            identity = await verify_write_identity(client)
        authentication = {
            "status": "verified",
            "user_id": identity["user_id"],
            "username": identity["username"],
            "permissions": identity["permissions"],
        }
    except Exception as exc:
        authentication = {
            "status": "unavailable",
            "error": (
                str(exc) if isinstance(exc, PermissionError) else type(exc).__name__
            ),
        }
    token = load_oauth_token()
    expires_at = (token or {}).get("expires_at")
    authentication["expires_at"] = expires_at if _is_timestamp(expires_at) else None
    authentication["token_state"] = (
        "missing"
        if token is None
        else "expired" if _token_is_expired(token) else "present"
    )
    verified = authentication["status"] == "verified"
    form = _host_supports_form()
    auth_error = str(authentication.get("error", ""))
    if verified:
        next_steps.append(
            "Review the API target, account and exact proposal before requesting publication."
        )
    elif authentication["token_state"] in {"missing", "expired"} or any(
        text in auth_error for text in ("write_api", "HTTP 401", "HTTP 403")
    ):
        next_steps.append(
            authentication_hint(reauthorize=authentication["token_state"] == "expired")
        )
    else:
        next_steps.append(
            "Check OSM connectivity and write_api permission. Run check_authentication again."
        )
    if form is False:
        next_steps.append(
            "Use a host with MCP form elicitation for edits requiring confirmation."
        )
    return {
        "success": True,
        "data": {
            **common,
            "checks_passed": verified and providers_valid,
            "environment": config.api_environment,
            "api_target": config.current_api_base_url,
            "web_target": config.current_web_base_url,
            "write_profile": config.osm_write_profile,
            "authentication": authentication,
            "production_confirmation": {
                "required": True,
                "mechanism": "MCP elicitation bound to proposal SHA-256",
                "host_form_supported": form,
            },
            "host_confirmation_required": {
                "roads_and_node_tags": requires_host_confirmation("node_tag_update"),
                "poi_and_transit": True,
            },
            "proposal_tools": [
                "list_edit_proposals",
                "get_edit_proposal",
                "verify_osm_edit",
            ],
            "prompts": [prompt.name for prompt in await mcp.list_prompts()],
            "safe_write_tools": [
                "preview_bus_route_master",
                "preview_bus_route_master_update",
                "preview_bus_stop_area",
                "preview_bus_route",
                "preview_bus_route_update",
                "preview_bus_way_split",
                "preview_node_create",
                "preview_poi_polygon_create",
                "review_poi_polygon_duplicates",
                "review_node_create_duplicates",
                "preview_node_tag_edit",
                "preview_track_road_edit",
                "apply_osm_edit",
            ],
            "bus_route_tools": [
                "find_bus_route_stops",
                "suggest_bus_route_ways",
                "suggest_bus_route_stops",
                "review_bus_return_trip",
                "preview_bus_route_master",
                "preview_bus_route_master_update",
                "preview_bus_stop_area",
                "preview_bus_route",
                "preview_bus_route_update",
                "preview_bus_way_split",
                "apply_osm_edit",
                "verify_osm_edit",
            ],
            "limits": {
                **gpx_limits,
                "proposal_ttl_seconds": config.osm_track_proposal_ttl_seconds,
                "local_changeset_elements": config.max_changeset_size,
            },
        },
    }


@profile_tool(annotations=READ_ONLY)
async def inspect_map_context(
    bbox: str,
    highway_only: bool = False,
    max_elements: int = 5_000,
) -> Dict[str, Any]:
    """Return stable OSM IDs, versions, tags and GeoJSON for a small bbox."""
    try:
        min_lon, min_lat, max_lon, max_lat = _parse_bbox(bbox)
        if not 1 <= max_elements <= 10_000:
            raise ValueError("max_elements must be between 1 and 10000")
        normalized = f"{min_lon},{min_lat},{max_lon},{max_lat}"
        async with get_public_client() as client:
            response = await client.get(
                f"{config.current_api_base_url}/map", params={"bbox": normalized}
            )
        response.raise_for_status()
        root = parse_xml(response.text)
        nodes: Dict[int, Dict[str, Any]] = {}
        for element in root.findall("node"):
            node_id = int(element.get("id", "0"))
            nodes[node_id] = {
                "id": node_id,
                "version": int(element.get("version", "0")),
                "lat": float(element.get("lat", "0")),
                "lon": float(element.get("lon", "0")),
                "tags": _tags(element),
            }
        elements: List[Dict[str, Any]] = []
        features: List[Dict[str, Any]] = []
        for element in root.findall("way"):
            tags = _tags(element)
            if highway_only and "highway" not in tags:
                continue
            way_id = int(element.get("id", "0"))
            refs = [int(nd.get("ref", "0")) for nd in element.findall("nd")]
            coordinates = [
                [nodes[ref]["lon"], nodes[ref]["lat"]] for ref in refs if ref in nodes
            ]
            record = {
                "type": "way",
                "id": way_id,
                "version": int(element.get("version", "0")),
                "node_ids": refs,
                "tags": tags,
            }
            elements.append(record)
            if len(coordinates) >= 2:
                features.append(
                    {
                        "type": "Feature",
                        "properties": {
                            "osm_type": "way",
                            "osm_id": way_id,
                            "version": record["version"],
                            **tags,
                        },
                        "geometry": {
                            "type": "LineString",
                            "coordinates": coordinates,
                        },
                    }
                )
        if not highway_only:
            for node in nodes.values():
                if not node["tags"]:
                    continue
                elements.append(
                    {
                        "type": "node",
                        "id": node["id"],
                        "version": node["version"],
                        "tags": node["tags"],
                    }
                )
        if len(elements) > max_elements:
            raise ValueError(
                f"Area contains {len(elements)} selected elements; narrow the bbox"
            )
        return {
            "success": True,
            "data": {
                "bbox": normalized,
                "elements": elements,
                "geojson": {"type": "FeatureCollection", "features": features},
                "node_count": len(nodes),
                "selected_element_count": len(elements),
            },
        }
    except Exception as exc:
        return {
            "success": False,
            "error": type(exc).__name__,
            "message": "Failed to inspect the requested map area",
            "detail": describe_exception(exc),
        }


@profile_tool(annotations=READ_ONLY)
async def list_edit_proposals(
    status: Optional[str] = None, limit: int = 20
) -> Dict[str, Any]:
    """List local proposal status and next steps without raw GPX tracks.

    Filter by PREVIEWED, AWAITING_APPROVAL, EXPIRED, SUPERSEDED, APPLYING,
    RECONCILE_REQUIRED, APPLIED, FAILED or STALE. Open a saved edit with
    get_edit_proposal before acting on it.
    """
    return {
        "success": True,
        "data": [overview(p) for p in _PROPOSAL_STORE.list(status=status, limit=limit)],
    }


@profile_tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
async def get_edit_proposal(proposal_id: str) -> Dict[str, Any]:
    """Reopen a saved proposal for the current API without uploading or approving it.

    Read its status, source, warnings, exact proposed operations, before/after
    node tag changes, digest and next steps. Includes proposed map coordinates
    where relevant. This local snapshot does not recheck live OSM data.
    """
    proposal = _PROPOSAL_STORE.get(proposal_id, include_expired=True)
    if proposal is None:
        return {
            "success": False,
            "error": "Unknown proposal",
            "next_steps": ["Call list_edit_proposals."],
        }
    try:
        return {"success": True, "data": review_details(proposal)}
    except ValueError as exc:
        return {"success": False, "error": str(exc)}


@profile_tool(annotations=READ_ONLY)
async def verify_osm_edit(proposal_id: str) -> Dict[str, Any]:
    """Verify an upload or reconcile saved evidence without repeating the write.

    For an uncertain outcome, use the original API and account. A missing or
    ambiguous mapping requires manual review. Never repeat the upload.
    """
    proposal = _PROPOSAL_STORE.get(proposal_id, include_expired=True)
    if proposal is None:
        return {"success": False, "error": "Unknown proposal"}
    if proposal.api_target != config.current_api_base_url:
        return {"success": False, "error": "Proposal belongs to a different API target"}
    if proposal.payload.get("action") in TRANSIT_ACTIONS:
        from .transit_apply import verify_transit_edit

        return await verify_transit_edit(proposal_id)
    if proposal.payload.get("action") in POI_CREATE_ACTIONS:
        from . import track_tools

        if (
            canonical_digest(proposal.payload, proposal.api_target, proposal.osm_uid)
            != proposal.digest
        ):
            return {"success": False, "error": "Stored proposal digest mismatch"}
        if (
            proposal.status in {"APPLYING", "RECONCILE_REQUIRED"}
            and proposal.changeset_id
        ):
            if proposal.osm_uid is None:
                return {"success": False, "error": "Unbound node-create proposal"}
            review = track_tools.Proposal(
                proposal_id=proposal.proposal_id,
                created_at=proposal.created_at,
                expires_at=proposal.expires_at,
                payload=proposal.payload,
                digest=proposal.digest,
                status=proposal.status,
                api_target=proposal.api_target,
                osm_uid=proposal.osm_uid,
            )
            reconciliation = await track_tools._reconcile_created_node(
                review,
                proposal.changeset_id,
                known_diff=(proposal.receipt or {}).get("diff_results"),
            )
            if reconciliation.get("status") != "reconciled":
                return {
                    "success": False,
                    "status": proposal.status,
                    "data": {
                        **_changeset_info(proposal),
                        "reconciliation": reconciliation,
                    },
                    "next_steps": [
                        "Check the original changeset and verify again. Do not upload again."
                    ],
                }
            receipt = track_tools._node_create_receipt(
                review, proposal.changeset_id, reconciliation
            )
            proposal = _PROPOSAL_STORE.record_reconciliation(
                proposal_id,
                proposal.digest,
                proposal.api_target,
                int(proposal.osm_uid),
                receipt,
                allow_applying=proposal.status == "APPLYING",
            )
            track_tools._PROPOSALS.pop(proposal_id, None)
        if proposal.status != "APPLIED" or not proposal.receipt:
            return {
                "success": False,
                "error": "Proposal is not applied",
                "status": proposal.status,
            }
        async with get_public_client() as client:
            verification = await track_tools._verify_created_poi(
                client,
                proposal.receipt.get("diff_results", []),
                proposal.payload,
                proposal.receipt["changeset_id"],
            )
        return {
            "success": verification["status"] == "verified",
            "data": {
                "proposal_id": proposal_id,
                **track_tools._poi_create_identity(
                    proposal.payload, proposal.receipt.get("diff_results", [])
                ),
                "changeset_id": proposal.receipt["changeset_id"],
                "changeset_url": proposal.receipt.get("changeset_url"),
                "verification": verification,
            },
        }
    if proposal.status == "RECONCILE_REQUIRED" or (
        proposal.status == "APPLYING" and proposal.receipt
    ):
        return await _reconcile_versioned_upload(proposal)
    if proposal.status == "APPLYING":
        return {
            "success": False,
            "status": proposal.status,
            "error": "Upload in progress or interrupted before a receipt was saved",
            "data": _changeset_info(proposal),
            "next_steps": [
                "Wait for the uploader. If interrupted, inspect the original changeset. Do not repeat the upload."
            ],
        }
    if proposal.status != "APPLIED" or not proposal.receipt:
        return {
            "success": False,
            "error": "Proposal is not applied",
            "status": proposal.status,
            "data": _changeset_info(proposal),
        }
    async with get_public_client() as client:
        verification = await verify_stored_upload(client, proposal)
    return {
        "success": verification["status"] == "verified",
        "data": {**_changeset_info(proposal), "verification": verification},
    }


def _changeset_info(proposal: StoredProposal) -> Dict[str, Any]:
    return {
        "proposal_id": proposal.proposal_id,
        "changeset_id": proposal.changeset_id,
        "changeset_url": (
            f"{config.current_web_base_url}/changeset/{proposal.changeset_id}"
            if proposal.changeset_id
            and proposal.api_target == config.current_api_base_url
            else None
        ),
    }


async def _reconcile_versioned_upload(proposal: StoredProposal) -> Dict[str, Any]:
    """Only the exact historical versions can resolve a saved road or tag diff."""
    info = _changeset_info(proposal)
    receipt = proposal.receipt or {}
    failure: Dict[str, Any] = {
        "success": False,
        "status": proposal.status,
        "data": info,
        "next_steps": [
            "Inspect the original changeset. Do not repeat the upload.",
            "Retry verify_osm_edit if historical readback was unavailable.",
        ],
    }
    if (
        not receipt.get("diff_results")
        or not proposal.changeset_id
        or not proposal.osm_uid
        or canonical_digest(proposal.payload, proposal.api_target, proposal.osm_uid)
        != proposal.digest
    ):
        return {
            **failure,
            "error": "Missing or inconsistent upload evidence. Manual review required.",
        }
    try:
        async with get_authenticated_client() as client:
            identity = await verify_write_identity(client)
            if int(identity["user_id"]) != proposal.osm_uid:
                raise PermissionError("Use the OSM account that reviewed this proposal")
            verification = await verify_stored_upload(client, proposal)
        if verification["status"] != "verified":
            return {
                **failure,
                "error": "Historical readback could not confirm every approved operation",
                "data": {**info, "verification": verification},
            }
        resolved = _PROPOSAL_STORE.record_reconciliation(
            proposal.proposal_id,
            proposal.digest,
            config.current_api_base_url,
            proposal.osm_uid,
            {
                **receipt,
                **info,
                "proposal_digest": proposal.digest,
                "api_target": proposal.api_target,
                "osm_uid": proposal.osm_uid,
                "summary": proposal.payload.get("summary"),
                "verification": verification,
                "reconciliation": {
                    "status": "reconciled",
                    "evidence": "versioned readback",
                },
            },
            allow_applying=proposal.status == "APPLYING",
        )
    except Exception as exc:
        return {**failure, "error": describe_exception(exc)}
    return {
        "success": True,
        "status": resolved.status,
        "data": {**info, "verification": verification},
        "message": "Verified the original upload against OSM history. No edit was sent.",
    }


__all__ = [
    "get_edit_capabilities",
    "get_edit_proposal",
    "inspect_map_context",
    "list_edit_proposals",
    "verify_osm_edit",
]
