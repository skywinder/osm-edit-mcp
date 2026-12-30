"""Serialize OSM map extracts without dropping ways or relation membership."""

import xml.etree.ElementTree as ET
from collections import defaultdict
from typing import Any, cast

METADATA = ("version", "changeset", "timestamp", "user", "uid")


def export_xml(elements: list[dict[str, Any]], include_metadata: bool) -> str:
    root = ET.Element("osm", version="0.6", generator="OSM-Edit-MCP")
    for element in elements:
        kind = element["type"]
        fields: tuple[str, ...] = ("id", "lat", "lon") if kind == "node" else ("id",)
        fields += METADATA if include_metadata else ()
        item = ET.SubElement(
            root, kind, {key: str(element[key]) for key in fields if key in element}
        )
        for node_id in element.get("nodes", []):
            ET.SubElement(item, "nd", ref=str(node_id))
        for member in element.get("members", []):
            ET.SubElement(
                item,
                "member",
                type=member["type"],
                ref=str(member["ref"]),
                role=member.get("role", ""),
            )
        for key, value in element.get("tags", {}).items():
            ET.SubElement(item, "tag", k=key, v=value)
    return cast(
        bytes, ET.tostring(root, encoding="utf-8", xml_declaration=True)
    ).decode()


def _rings(parts: list[list[int]]) -> list[list[int]]:
    """Join outer or inner way fragments by node identity, in either orientation."""
    remaining = dict(enumerate(parts))
    endpoints: dict[int, set[int]] = defaultdict(set)
    for index, part in remaining.items():
        if part[0] != part[-1]:
            endpoints[part[0]].add(index)
            endpoints[part[-1]].add(index)
    rings = []
    while remaining:
        index, part = remaining.popitem()
        ring = part.copy()
        if ring[0] != ring[-1]:
            endpoints[ring[0]].remove(index)
            endpoints[ring[-1]].remove(index)
        while ring[0] != ring[-1]:
            end = ring[-1]
            nearby = endpoints[end]
            if len(nearby) != 1:
                raise ValueError("Relation has an open or ambiguous ring")
            index = next(iter(nearby))
            part = remaining.pop(index)
            endpoints[part[0]].remove(index)
            endpoints[part[-1]].remove(index)
            ring.extend((part if part[0] == end else part[::-1])[1:])
        if len(set(ring)) < 3:
            raise ValueError("Relation has a degenerate ring")
        rings.append(ring)
    return rings


def _contains(ring: list[list[float]], point: list[float]) -> bool:
    x, y = point
    inside = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def _signed_area(ring: list[list[float]]) -> float:
    x, y = ring[0]
    return sum(
        (ax - x) * (by - y) - (bx - x) * (ay - y)
        for (ax, ay), (bx, by) in zip(ring, ring[1:])
    )


def _polygon_geometry(
    element: dict[str, Any], ways: dict[int, list[int]], points: dict[int, list[float]]
) -> dict[str, Any]:
    parts: dict[str, list[list[int]]] = {"outer": [], "inner": []}
    for member in element["members"]:
        role = member.get("role") or "outer"
        if member["type"] == "way" and role in parts:
            ids = ways[member["ref"]]
            if len(ids) < 2:
                raise ValueError("Invalid polygon member")
            parts[role].append(ids)
    polygons = []
    for ring in _rings(parts["outer"]):
        coordinates = [points[node_id] for node_id in ring]
        polygons.append(
            [coordinates if _signed_area(coordinates) > 0 else coordinates[::-1]]
        )
    if not polygons:
        raise ValueError("Relation has no outer ring")
    for ring in _rings(parts["inner"]):
        hole = [points[node_id] for node_id in ring]
        containing = [polygon for polygon in polygons if _contains(polygon[0], hole[0])]
        if not containing:
            raise ValueError("Relation has an unassigned inner ring")
        polygon = min(containing, key=lambda candidate: abs(_signed_area(candidate[0])))
        polygon.append(hole if _signed_area(hole) < 0 else hole[::-1])
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def export_geojson(
    elements: list[dict[str, Any]], include_metadata: bool
) -> dict[str, Any]:
    points = {
        e["id"]: [e["lon"], e["lat"]]
        for e in elements
        if e["type"] == "node" and "lat" in e and "lon" in e
    }
    ways = {e["id"]: e.get("nodes", []) for e in elements if e["type"] == "way"}
    primitive_geometry: dict[tuple[str, int], dict[str, Any]] = {
        ("node", node_id): {"type": "Point", "coordinates": coords}
        for node_id, coords in points.items()
    }
    for element in elements:
        if element["type"] != "way":
            continue
        ids = ways[element["id"]]
        if len(ids) < 2 or any(node_id not in points for node_id in ids):
            continue
        coordinates = [points[node_id] for node_id in ids]
        tags = element.get("tags", {})
        is_area = tags.get("area") == "yes" or (
            tags.get("area") != "no"
            and (
                tags.get("building") not in (None, "no")
                or tags.get("leisure") == "pitch"
            )
        )
        if is_area and len(set(ids)) >= 3 and ids[0] == ids[-1]:
            if _signed_area(coordinates) < 0:
                coordinates.reverse()
            way_geometry: dict[str, Any] = {
                "type": "Polygon",
                "coordinates": [coordinates],
            }
        else:
            way_geometry = {"type": "LineString", "coordinates": coordinates}
        primitive_geometry["way", element["id"]] = way_geometry

    features = []
    area_relations: dict[tuple[str, int], dict[str, Any]] = {}
    for element in elements:
        if element["type"] == "relation" and element.get("tags", {}).get("type") in {
            "multipolygon",
            "boundary",
        }:
            try:
                area_relations["relation", element["id"]] = _polygon_geometry(
                    element, ways, points
                )
            except (KeyError, ValueError):
                pass

    for element in elements:
        kind, osm_id = element["type"], element["id"]
        geometry = primitive_geometry.get((kind, osm_id)) or area_relations.get(
            (kind, osm_id)
        )
        complete = geometry is not None
        if kind == "relation" and geometry is None:
            members = element.get("members", [])
            member_geometries = [
                primitive_geometry.get((member["type"], member["ref"]))
                or area_relations.get((member["type"], member["ref"]))
                for member in members
            ]
            available = [item for item in member_geometries if item is not None]
            if available:
                geometry = {"type": "GeometryCollection", "geometries": available}
            complete = (
                bool(available)
                and len(available) == len(members)
                and (
                    element.get("tags", {}).get("type")
                    not in {"multipolygon", "boundary"}
                )
            )
        properties = {
            "id": osm_id,
            "type": kind,
            "tags": element.get("tags", {}),
            "geometry_complete": complete,
        }
        for key in ("nodes", "members") + (METADATA if include_metadata else ()):
            if key in element:
                properties[key] = element[key]
        features.append(
            {"type": "Feature", "geometry": geometry, "properties": properties}
        )
    return {"type": "FeatureCollection", "features": features}
