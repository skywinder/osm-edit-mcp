"""Review grouping mapped boarding objects in a PTv2 stop_area relation."""

import html
import json
from itertools import combinations
from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from . import track_tools
from .app import profile_tool
from .auth import verify_write_identity
from .config import config
from .http_client import describe_exception, get_authenticated_client, get_public_client
from .transit_apply import read_member_parents
from .transit_data import element_tags, read_relation
from .transit_geometry import _distance, _point, _role
from .transit_platforms import ObjectId, StopKey, StopRef, fetch_bus_objects
from .transit_tools import Label, SourceBasis, _text
from .transit_update import route_changes


async def _read_area(client: Any, relation_id: int) -> dict[str, Any]:
    area = await read_relation(client, relation_id)
    tags = area["tags"]
    if (tags.get("type"), tags.get("public_transport")) != (
        "public_transport",
        "stop_area",
    ):
        raise ValueError("Select an existing public_transport=stop_area relation")
    if tags.get("bus") == "no":
        raise ValueError("The existing stop_area explicitly excludes buses")
    return area


async def _boarding_context(
    client: Any, selected: list[StopKey]
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, dict[str, int]]]:
    _, _, objects, geometry = await fetch_bus_objects(client, [], selected)
    members = [
        {
            "type": kind,
            "ref": ref,
            "role": _role(objects[kind, ref]),
            "version": objects[kind, ref]["version"],
        }
        for kind, ref in selected
    ]
    parents = await read_member_parents(client, selected)
    areas: dict[str, dict[str, int]] = {}
    for relation_id, relation in parents.items():
        tags = element_tags(relation)
        if tags.get("public_transport") == "stop_area":
            if tags.get("type") != "public_transport":
                raise ValueError(f"Review malformed stop area relation/{relation_id}")
            areas[str(relation_id)] = {
                "version": int(relation.attrib["version"]),
            }
    if any(
        _distance(_point(a), _point(b)) > 250
        for a, b in combinations(objects.values(), 2)
    ):
        raise ValueError(
            "Selected objects are more than 250 m apart. Review the stop grouping"
        )
    return members, geometry, areas


async def validate_stop_area_context(client: Any, payload: dict[str, Any]) -> None:
    before = payload.get("relation_before")
    if before is not None and await _read_area(client, before["id"]) != before:
        raise ValueError("The stop area changed since preview")
    members, geometry, areas = await _boarding_context(
        client, [(m["type"], m["ref"]) for m in payload["boarding_members"]]
    )
    if (
        members != payload["boarding_members"]
        or geometry != payload["boarding_geometry_versions"]
        or areas != payload["parent_stop_areas"]
    ):
        raise ValueError(
            "Stop area members, geometry or parent areas changed since preview"
        )


@profile_tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    )
)
async def preview_bus_stop_area(
    source: Label,
    stop_members: (
        Annotated[list[StopRef], Field(min_length=1, max_length=50)] | None
    ) = None,
    relation_id: ObjectId | None = None,
    tag_changes: (
        dict[Literal["name", "ref", "operator", "network"], Label | None] | None
    ) = None,
    source_basis: SourceBasis = "unconfirmed",
    prepare_upload: bool = False,
) -> dict[str, Any]:
    """Review creation or update of a stop_area from existing bus boarding objects.

    Supply observed stop positions and platforms that form one stop area. Supply
    relation_id to update its name, ref, operator, network or complete boarding
    member list. Unrelated tags and auxiliary members of an existing area are
    preserved. A stop_area groups objects and does not become a bus route member.
    """
    try:
        source = _text(source)
        async with get_public_client() as client:
            before = (
                await _read_area(client, relation_id)
                if relation_id is not None
                else None
            )
            old_members = before["members"] if before else []
            old_boarding = [m for m in old_members if m["role"] in {"stop", "platform"}]
            selected = (
                [member.key() for member in stop_members]
                if stop_members is not None
                else [(m["type"], m["ref"]) for m in old_boarding]
            )
            minimum = 1 if before else 2
            if not minimum <= len(selected) <= 50 or len(set(selected)) != len(
                selected
            ):
                raise ValueError(
                    f"Select {minimum}–50 distinct mapped boarding objects"
                )
            boarding, geometry, parent_areas = await _boarding_context(client, selected)
        issues = []
        others = sorted(int(ref) for ref in parent_areas if int(ref) != relation_id)
        if others:
            issues.append(f"Selected objects already belong to stop areas {others}")
        if source_basis == "unconfirmed":
            issues.append("Confirm the physical grouping with evidence")
        tags = (
            dict(before["tags"])
            if before
            else {
                "type": "public_transport",
                "public_transport": "stop_area",
                "bus": "yes",
            }
        )
        for key, value in (tag_changes or {}).items():
            if key not in {"name", "ref", "operator", "network"}:
                raise ValueError(f"Unsupported stop_area tag change: {key}")
            if value is None:
                tags.pop(key, None)
            else:
                tags[key] = _text(value)
        aux = [m for m in old_members if m["role"] not in {"stop", "platform"}]
        aux_refs = {(m["type"], m["ref"]) for m in aux}
        if set(selected) & aux_refs:
            issues.append(
                "A selected boarding object is already an auxiliary member. Review its existing role."
            )
        if stop_members is None and before:
            # Keep the exact existing order and roles for a tag-only update.
            if any(
                old["role"] != new["role"] for old, new in zip(old_boarding, boarding)
            ):
                issues.append(
                    "Existing boarding roles disagree with current object tags. Review the member list."
                )
            members = old_members
        else:
            boarding_iter = iter(boarding)
            members = []
            for member in old_members:
                replacement = (
                    next(boarding_iter, None)
                    if member["role"] in {"stop", "platform"}
                    else member
                )
                if replacement is not None:
                    members.append(replacement)
            members.extend(boarding_iter)
        changes = route_changes(before or {"tags": {}, "members": []}, tags, members)
        if before is not None and not (changes["tags"] or changes["members"]):
            issues.append(
                "The proposed stop area is identical to its current OSM version"
            )
        summary = {
            "stop_area": tags.get("name") or tags.get("ref") or "Bus stop area",
            "relation_id": relation_id,
            "boarding_members": len(boarding),
        }
        data = {
            "summary": summary,
            "relation_before": before,
            "relation_tags": tags,
            "members": members,
            "changes": changes,
            "blocking_issues": issues,
            "existing_stop_area_ids": others,
            "api_target": config.current_api_base_url,
            "source": source,
            "source_basis": source_basis,
        }
        if prepare_upload and not issues:
            payload = {
                "action": "bus_stop_area_update" if before else "bus_stop_area_create",
                "relation_before": before,
                "relation_tags": tags,
                "members": members,
                "boarding_members": boarding,
                "boarding_geometry_versions": geometry,
                "parent_stop_areas": parent_areas,
                "summary": summary,
                "blocking_issues": issues,
                "source_basis": source_basis,
                "changeset_source": source,
                "changeset_comment": (
                    f"Update bus stop area relation/{relation_id}"
                    if before
                    else "Group mapped bus stops in a stop area"
                ),
                "_review": {"changes": changes},
            }
            async with get_authenticated_client() as client:
                identity = await verify_write_identity(client)
            proposal = track_tools._store_proposal(payload, int(identity["user_id"]))
            data.update(
                proposal_id=proposal.proposal_id,
                proposal_digest=proposal.digest,
                preview_uri=f"ui://osm-edit/proposal/{proposal.proposal_id}",
                expires_at_unix=proposal.expires_at,
            )
        return {"success": not issues, "data": data}
    except Exception as exc:
        return track_tools._failure(
            type(exc).__name__,
            "Could not prepare the bus stop area",
            detail=describe_exception(exc),
        )


def stop_area_review_html(proposal: track_tools.Proposal) -> str:
    payload = proposal.payload
    changes = html.escape(
        json.dumps(payload["_review"]["changes"], ensure_ascii=False, indent=2)
    )
    return (
        "<!doctype html><meta charset=utf-8><title>Review bus stop area</title>"
        f"<h1>Review bus stop area</h1><pre>{changes}</pre>"
        f"<p>SHA-256 {html.escape(proposal.digest)}</p>"
    )
