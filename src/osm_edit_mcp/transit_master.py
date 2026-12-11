"""Group existing, separately reviewed bus directions in a new route master."""

import html
import json
from typing import Annotated, Any, Literal

from defusedxml.ElementTree import fromstring as parse_xml
from mcp.types import ToolAnnotations
from pydantic import Field

from . import track_tools
from .app import profile_tool
from .auth import verify_write_identity
from .config import config
from .http_client import describe_exception, get_authenticated_client, get_public_client
from .node_tools import _text as check_text
from .transit_data import element_tags, read_relation
from .transit_platforms import ObjectId
from .transit_tools import Label, SourceBasis, _text
from .transit_update import route_changes


async def _directions(client: Any, ids: list[int]) -> list[dict[str, Any]]:
    response = await client.get(
        f"{config.current_api_base_url}/relations",
        params={"relations": ",".join(map(str, ids))},
    )
    response.raise_for_status()
    root = parse_xml(response.content)
    by_id = {int(child.attrib["id"]): child for child in root}
    if root.tag != "osm" or set(by_id) != set(ids) or len(root) != len(ids):
        raise ValueError("Expected every selected direction exactly once from OSM")
    rows = []
    for ref in ids:
        rel = by_id[ref]
        tags = element_tags(rel)
        version = int(rel.attrib["version"])
        if (
            rel.tag != "relation"
            or rel.get("visible") == "false"
            or version < 1
            or tags.get("type") != "route"
            or tags.get("route") != "bus"
            or tags.get("public_transport:version") != "2"
            or not tags.get("ref", "").strip()
            or not any(
                m.get("type") == "way" and m.get("role") == ""
                for m in rel.findall("member")
            )
        ):
            raise ValueError(
                f"Relation {ref} must be a visible PTv2 bus route with a ref and road members"
            )
        response = await client.get(
            f"{config.current_api_base_url}/relation/{ref}/relations"
        )
        response.raise_for_status()
        parents = parse_xml(response.content)
        if parents.tag != "osm" or any(p.tag != "relation" for p in parents):
            raise ValueError(f"Invalid parent relation response for {ref}")
        masters = sorted(
            int(p.attrib["id"])
            for p in parents
            if element_tags(p).get("type") == "route_master"
        )
        rows.append(
            {
                "relation_id": ref,
                "version": version,
                "existing_master_ids": masters,
                "tags": {
                    k: tags[k]
                    for k in ("ref", "from", "to", "via", "name", "operator", "network")
                    if k in tags
                },
            }
        )
    return rows


async def validate_master_context(client: Any, payload: dict[str, Any]) -> None:
    before = payload.get("relation_before")
    if before is not None and await _read_master(client, before["id"]) != before:
        raise ValueError("The route master changed since preview")
    own_id = before["id"] if before else None
    rows = await _directions(client, [m["ref"] for m in payload["members"]])
    if rows != payload["directions"] or _other_masters(rows, own_id):
        raise ValueError(
            "A direction or its route master changed. Review a fresh proposal."
        )


def _other_masters(rows: list[dict[str, Any]], own_id: int | None) -> list[int]:
    return sorted(
        {
            master_id
            for row in rows
            for master_id in row["existing_master_ids"]
            if master_id != own_id
        }
    )


async def _read_master(client: Any, relation_id: int) -> dict[str, Any]:
    relation = await read_relation(client, relation_id)
    tags = relation["tags"]
    members = relation["members"]
    if (tags.get("type"), tags.get("route_master")) != ("route_master", "bus"):
        raise ValueError("Select an existing bus route_master relation")
    if any(m["type"] != "relation" or m["role"] != "" for m in members):
        raise ValueError("This route_master contains unsupported member types or roles")
    return relation


@profile_tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    )
)
async def preview_bus_route_master(
    route_relation_ids: Annotated[list[ObjectId], Field(min_length=2, max_length=50)],
    source: Label,
    source_basis: Literal[
        "survey", "local_knowledge", "compatible_license", "permission", "unconfirmed"
    ] = "unconfirmed",
    name: Label | None = None,
    prepare_upload: bool = False,
) -> dict[str, Any]:
    """Review grouping independently checked PTv2 bus directions or variants of one line.
    Supply existing direction relation IDs in the desired member order and the source
    confirming they belong together. Inspect terminals, tags and existing master IDs.
    An eligible preview with prepare_upload=true can be applied using apply_osm_edit.
    """
    try:
        if not 2 <= len(route_relation_ids) <= 50 or len(
            set(route_relation_ids)
        ) != len(route_relation_ids):
            raise ValueError("Select 2–50 distinct direction relations")
        check_text(source)
        async with get_public_client() as client:
            rows = await _directions(client, route_relation_ids)
        ref = rows[0]["tags"]["ref"]
        issues = []
        if any(row["tags"]["ref"] != ref for row in rows):
            issues.append("The route references differ")
        existing = sorted(
            {master_id for row in rows for master_id in row["existing_master_ids"]}
        )
        if existing:
            issues.append(
                f"Review the existing route masters {existing} before grouping directions"
            )
        if source_basis == "unconfirmed":
            issues.append("Confirm that these directions belong to the same line")
        tags = {"type": "route_master", "route_master": "bus", "ref": ref}
        if name is not None:
            check_text(name)
            tags["name"] = name
        for key in ("network", "operator"):
            values = {row["tags"].get(key) for row in rows}
            if len(values) == 1 and None not in values:
                tags[key] = rows[0]["tags"][key]
            if key == "network" and len(values - {None}) > 1:
                issues.append("Selected directions have different mapped networks")
        members = [
            {
                "type": "relation",
                "ref": row["relation_id"],
                "role": "",
                "version": row["version"],
            }
            for row in rows
        ]
        summary = {
            "route_master": "bus",
            "ref": ref,
            "direction_relations": route_relation_ids,
        }
        data: dict[str, Any] = {
            "summary": summary,
            "relation_tags": tags,
            "members": members,
            "directions": rows,
            "existing_master_ids": existing,
            "existing_master_urls": [
                f"{config.current_web_base_url}/relation/{master_id}"
                for master_id in existing
            ],
            "blocking_issues": issues,
            "api_target": config.current_api_base_url,
            "source": source,
            "source_basis": source_basis,
        }
        if prepare_upload and not issues:
            comment = f"Group directions of bus {ref} in a route master"
            check_text(comment)
            payload = {
                "action": "bus_route_master_create",
                "directions": rows,
                "relation_tags": tags,
                "members": members,
                "summary": summary,
                "blocking_issues": issues,
                "changeset_source": source,
                "source_basis": source_basis,
                "changeset_comment": comment,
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
            "Could not prepare the bus route master",
            detail=describe_exception(exc),
        )


@profile_tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    )
)
async def preview_bus_route_master_update(
    relation_id: ObjectId,
    source: Label,
    route_relation_ids: (
        Annotated[list[ObjectId], Field(min_length=1, max_length=50)] | None
    ) = None,
    tag_changes: (
        dict[Literal["ref", "name", "network", "operator"], Label | None] | None
    ) = None,
    source_basis: SourceBasis = "unconfirmed",
    prepare_upload: bool = False,
) -> dict[str, Any]:
    """Review changes to an existing bus route_master without modifying its directions.

    Omit the direction list to keep it, or provide a complete, ordered replacement.
    Only requested tags change. Supply evidence that the directions belong together.
    Eligible proposals use the usual digest approval and verified apply workflow.
    """
    try:
        source = _text(source)
        async with get_public_client() as client:
            before = await _read_master(client, relation_id)
            ids = (
                route_relation_ids
                if route_relation_ids is not None
                else [m["ref"] for m in before["members"]]
            )
            if (
                not 1 <= len(ids) <= 50
                or len(set(ids)) != len(ids)
                or relation_id in ids
            ):
                raise ValueError(
                    "Select 1–50 distinct direction relations, excluding the master"
                )
            rows = await _directions(client, ids)
        tags = dict(before["tags"])
        for key, value in (tag_changes or {}).items():
            if key not in {"ref", "name", "network", "operator"} or (
                key == "ref" and value is None
            ):
                raise ValueError(f"Unsupported route_master tag change: {key}")
            if value is None:
                tags.pop(key, None)
            else:
                tags[key] = _text(value)
        issues = []
        refs = {row["tags"]["ref"] for row in rows}
        if len(refs) != 1 or ("ref" in tags and tags["ref"] not in refs):
            issues.append(
                "Selected directions and the route master must agree on the route reference"
            )
        networks = {
            row["tags"]["network"] for row in rows if row["tags"].get("network")
        }
        if len(networks) > 1 or (
            networks and tags.get("network") and tags["network"] not in networks
        ):
            issues.append(
                "Selected directions and the route master must agree on the mapped network"
            )
        other = _other_masters(rows, relation_id)
        if other:
            issues.append(f"Selected directions belong to other route masters {other}")
        previous = {m["ref"] for m in before["members"]}
        if any(
            (relation_id in row["existing_master_ids"])
            != (row["relation_id"] in previous)
            for row in rows
        ):
            issues.append("The route master membership changed during inspection")
        if source_basis == "unconfirmed":
            issues.append("Confirm that these directions belong to the same line")
        members = [
            {
                "type": "relation",
                "ref": row["relation_id"],
                "role": "",
                "version": row["version"],
            }
            for row in rows
        ]
        changes = route_changes(before, tags, members)
        if not (changes["tags"] or changes["members"]):
            issues.append(
                "The proposed route master is identical to its current OSM version"
            )
        summary = {
            "route_master": "bus",
            "relation_id": relation_id,
            "original_version": before["version"],
            "ref": tags.get("ref"),
            "direction_relations": ids,
        }
        data: dict[str, Any] = {
            "summary": summary,
            "relation_before": before,
            "relation_tags": tags,
            "directions": rows,
            "members": members,
            "changes": changes,
            "blocking_issues": issues,
            "other_master_ids": other,
            "api_target": config.current_api_base_url,
            "source": source,
            "source_basis": source_basis,
        }
        if prepare_upload and not issues:
            payload = {
                "action": "bus_route_master_update",
                "relation_before": before,
                "directions": rows,
                "relation_tags": tags,
                "members": members,
                "summary": summary,
                "blocking_issues": issues,
                "source_basis": source_basis,
                "changeset_source": source,
                "changeset_comment": f"Update bus route master relation/{relation_id}",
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
            "Could not prepare the bus route master update",
            detail=describe_exception(exc),
        )


def master_review_html(proposal: track_tools.Proposal) -> str:
    payload = proposal.payload
    reviewed = {
        key: payload[key]
        for key in ("relation_tags", "members", "directions", "changeset_source")
    }
    if payload.get("relation_before") is not None:
        reviewed["changes"] = payload["_review"]["changes"]
    links = []
    for row in payload["directions"]:
        ref = row["relation_id"]
        tags = row["tags"]
        label = tags.get("name") or " → ".join(
            tags[key] for key in ("from", "to") if key in tags
        )
        url = html.escape(f"{config.current_web_base_url}/relation/{ref}", quote=True)
        links.append(
            f'<li><a href="{url}">OSM relation {ref}</a> {html.escape(label)}</li>'
        )
    return (
        "<!doctype html><meta charset=utf-8><title>Review bus route master</title>"
        "<h1>Review bus route master</h1><ol>"
        + "".join(links)
        + "</ol><pre>"
        + html.escape(json.dumps(reviewed, indent=2, ensure_ascii=False))
        + "</pre><p>SHA-256 "
        + html.escape(proposal.digest)
        + "</p>"
    )
