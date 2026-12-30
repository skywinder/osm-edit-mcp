"""OSM XML serialization and parsing helpers."""

import xml.etree.ElementTree as ET
from typing import Any, Dict

from defusedxml.ElementTree import fromstring as parse_xml
from xml.sax.saxutils import quoteattr


def build_tags_xml(tags: Dict[str, str]) -> str:
    """Serialise a tag dict into OSM <tag> elements with proper XML escaping.

    Tag keys and values come from user or model input and routinely contain
    characters that are special in XML - a name like `Bob's "Best" Fish & Chips`
    would otherwise produce malformed XML or inject extra elements into the
    changeset.
    """
    return "".join(
        f"<tag k={quoteattr(str(key))} v={quoteattr(str(value))}/>"
        for key, value in tags.items()
    )


def parse_osm_xml(xml_content: str) -> Dict[str, Any]:
    """Parse OSM XML response into JSON format."""
    try:
        root = parse_xml(xml_content)
        if root.tag != "osm" or root.find("error") is not None:
            raise ValueError
        result: Dict[str, Any] = {"elements": []}

        for element in root:
            if element.tag not in {"changeset", "node", "way", "relation"}:
                if element.tag in {"bounds", "note", "meta"}:
                    continue
                raise ValueError
            if not element.get("id") or any(
                not tag.get("k") or tag.get("v") is None
                for tag in element.findall("tag")
            ):
                raise ValueError
            if element.tag == "changeset":
                changeset_data = {
                    "type": "changeset",
                    "id": int(element.get("id", 0)),
                    "created_at": element.get("created_at", ""),
                    "closed_at": element.get("closed_at", ""),
                    "open": element.get("open") == "true",
                    "user": element.get("user", ""),
                    "uid": int(element.get("uid", 0)),
                    "changes_count": int(element.get("changes_count", 0)),
                    "comments_count": int(element.get("comments_count", 0)),
                    "tags": {},
                }  # type: Dict[str, Any]
                for key in ("min_lat", "min_lon", "max_lat", "max_lon"):
                    value = element.get(key)
                    if value is not None:
                        changeset_data[key] = float(value)

                for tag in element.findall("tag"):
                    changeset_data["tags"][tag.get("k")] = tag.get("v")

                result["elements"].append(changeset_data)
            elif element.tag in ["node", "way", "relation"]:
                elem_data = {
                    "type": element.tag,
                    "id": int(element.get("id", 0)),
                    "version": int(element.get("version", 0)),
                    "changeset": int(element.get("changeset", 0)),
                    "timestamp": element.get("timestamp", ""),
                    "user": element.get("user", ""),
                    "uid": int(element.get("uid", 0)),
                    "tags": {},
                }  # type: Dict[str, Any]

                if element.tag == "node":
                    if element.get("visible", "true") != "false":
                        lat, lon = float(element.attrib["lat"]), float(
                            element.attrib["lon"]
                        )
                        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                            raise ValueError
                        elem_data.update(lat=lat, lon=lon)
                elif element.tag == "way":
                    elem_data["nodes"] = [
                        int(nd.attrib["ref"]) for nd in element.findall("nd")
                    ]
                elif element.tag == "relation":
                    elem_data["members"] = []
                    for member in element.findall("member"):
                        ref = member.get("ref")
                        if ref is None or member.get("type") not in {
                            "node",
                            "way",
                            "relation",
                        }:
                            raise ValueError
                        elem_data["members"].append(
                            {
                                "type": member.get("type"),
                                "ref": int(ref),
                                "role": member.get("role", ""),
                            }
                        )

                # Parse tags
                for tag in element.findall("tag"):
                    elem_data["tags"][tag.get("k")] = tag.get("v")

                result["elements"].append(elem_data)

        return result
    except (ET.ParseError, KeyError, TypeError, ValueError, OverflowError):
        return {"error": "Failed to parse XML from the OSM API"}
