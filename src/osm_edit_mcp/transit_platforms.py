"""Typed boarding objects with complete geometry and versioned dependencies."""

import math
from typing import Annotated, Any, Iterable, Literal
from xml.etree.ElementTree import Element

from pydantic import BaseModel, ConfigDict, Field

from .area_export import _polygon_geometry, _signed_area
from .transit_data import _bulk_read, element_record, element_tags
from .transit_geometry import _role

ObjectId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
StopKey = tuple[str, int]
Records = dict[int, dict[str, Any]]
MAX_NODES = 12000
MAX_PLATFORM_NODES = 1000


class StopRef(BaseModel):
    """An OSM node, platform way or multipolygon platform relation."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["node", "way", "relation"]
    ref: ObjectId

    def key(self) -> StopKey:
        return self.type, self.ref


def stop_keys(
    stop_ids: list[int] | None, stop_members: list[StopRef] | None
) -> list[StopKey] | None:
    if stop_ids is not None and stop_members is not None:
        raise ValueError("Use stop_ids or stop_members, not both")
    if stop_members is not None:
        return [m.key() for m in stop_members]
    return [("node", ref) for ref in stop_ids] if stop_ids is not None else None


def _line_midpoint(points: list[list[float]]) -> list[float]:
    scale = math.cos(math.radians(points[0][1]))
    lengths = [
        math.hypot((b[0] - a[0]) * scale, b[1] - a[1])
        for a, b in zip(points, points[1:])
    ]
    remaining = sum(lengths) / 2
    for length, a, b in zip(lengths, points, points[1:]):
        if length and remaining <= length:
            return [x + (y - x) * remaining / length for x, y in zip(a, b)]
        remaining -= length
    return points[0]


def boarding_geometry(
    record: dict[str, Any], ways: Records, nodes: Records
) -> dict[str, Any]:
    if not _role(record):
        raise ValueError(
            f"{record['type']}/{record['id']} is not a mapped bus stop or platform"
        )
    kind = record["type"]
    if kind == "node":
        return record
    geometry: dict[str, Any]
    if kind == "way":
        refs = record["nodes"]
        if not 2 <= len(refs) <= MAX_PLATFORM_NODES:
            raise ValueError("Platform way has invalid or oversized geometry")
        coordinates = [[nodes[ref]["lon"], nodes[ref]["lat"]] for ref in refs]
        area_tag = record["tags"].get("area")
        if area_tag == "yes" and refs[0] != refs[-1]:
            raise ValueError("Platform area way is not closed")
        if refs[0] == refs[-1] and area_tag != "no":
            if len(set(refs)) < 3:
                raise ValueError("Platform area needs at least three distinct nodes")
            geometry = {"type": "Polygon", "coordinates": [coordinates]}
        else:
            geometry = {"type": "LineString", "coordinates": coordinates}
        outline = coordinates
    else:
        members = record["members"]
        boundary = [
            m["ref"]
            for m in members
            if m["type"] == "way" and m["role"] in {"", "outer", "inner"}
        ]
        if (
            record["tags"].get("type") != "multipolygon"
            or not boundary
            or len(boundary) != len(members)
            or sum(len(ways[ref]["nodes"]) for ref in boundary) > MAX_PLATFORM_NODES
        ):
            raise ValueError(
                "Platform relation must have a complete, bounded multipolygon"
            )
        refs_by_way = {ref: ways[ref]["nodes"] for ref in boundary}
        coordinates_by_node = {
            ref: [nodes[ref]["lon"], nodes[ref]["lat"]]
            for refs in refs_by_way.values()
            for ref in refs
        }
        geometry = _polygon_geometry(record, refs_by_way, coordinates_by_node)
        outline = (
            geometry["coordinates"][0]
            if geometry["type"] == "Polygon"
            else max(
                (polygon[0] for polygon in geometry["coordinates"]),
                key=lambda ring: abs(_signed_area(ring)),
            )
        )
    if any(abs(a[0] - b[0]) > 180 for a, b in zip(outline, outline[1:])):
        raise ValueError("Platform geometry crosses the antimeridian")
    if geometry["type"] == "LineString":
        lon, lat = _line_midpoint(outline)
    else:
        lon, lat = [sum(axis) / len(axis) for axis in zip(*outline[:-1])]
    return {**record, "lat": lat, "lon": lon, "geometry": geometry}


async def fetch_bus_objects(
    client: Any, road_ids: Iterable[int], stops: Iterable[StopKey]
) -> tuple[Records, Records, dict[StopKey, dict[str, Any]], dict[str, int]]:
    roads = set(road_ids)
    keys = set(stops)
    relations = await _bulk_read(
        client, "relation", {ref for kind, ref in keys if kind == "relation"}
    )
    boundary_ways = {
        m["ref"]
        for relation in relations.values()
        for m in relation["members"]
        if m["type"] == "way"
    }
    if len(boundary_ways) > MAX_NODES:
        raise ValueError("Too many platform geometry ways")
    way_records = await _bulk_read(
        client,
        "way",
        roads | boundary_ways | {ref for kind, ref in keys if kind == "way"},
    )
    node_ids = {ref for kind, ref in keys if kind == "node"}
    shape_nodes = {ref for way in way_records.values() for ref in way["nodes"]}
    if len(node_ids | shape_nodes) > MAX_NODES:
        raise ValueError("Route exceeds the 12000-node geometry review limit")
    nodes = await _bulk_read(client, "node", node_ids | shape_nodes)
    objects = {"node": nodes, "way": way_records, "relation": relations}
    boarding = {
        (kind, ref): boarding_geometry(objects[kind][ref], way_records, nodes)
        for kind, ref in keys
    }
    dependencies = {
        **{f"way/{ref}": way_records[ref]["version"] for ref in boundary_ways},
        **{f"node/{ref}": nodes[ref]["version"] for ref in shape_nodes},
    }
    return {ref: way_records[ref] for ref in roads}, nodes, boarding, dependencies


def stops_from_elements(elements: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    records: dict[str, Records] = {"node": {}, "way": {}, "relation": {}}
    areas: dict[StopKey, set[int]] = {}
    for item in elements:
        kind = item.get("type", "node")
        if kind in records:
            records[kind][item["id"]] = {**item, "type": kind}
        if (
            kind == "relation"
            and item.get("tags", {}).get("public_transport") == "stop_area"
        ):
            for member in item.get("members", []):
                if member.get("role") in {"stop", "platform", ""}:
                    areas.setdefault((member["type"], member["ref"]), set()).add(
                        item["id"]
                    )
    candidates = []
    for kind, group in records.items():
        for ref, item in group.items():
            if not _role(item):
                continue
            try:
                candidate = boarding_geometry(item, records["way"], records["node"])
            except (KeyError, ValueError):
                continue
            candidates.append(
                {**candidate, "stop_area_ids": sorted(areas.get((kind, ref), ()))}
            )
    return candidates


def map_stops(root: Element) -> list[dict[str, Any]]:
    if root.tag != "osm":
        raise ValueError("Expected a complete OSM map response")
    return stops_from_elements(
        element_record(element)
        for element in root
        if element.tag in {"node", "way", "relation"}
        and element.get("visible") != "false"
        and (
            element.tag != "relation"
            or element_tags(element).get("public_transport")
            in {"stop_area", "platform", "stop_position"}
            or element_tags(element).get("highway") == "platform"
        )
    )
