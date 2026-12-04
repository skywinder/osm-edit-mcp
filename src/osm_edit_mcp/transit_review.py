"""Shared map resources and GeoJSON for reviewing bus surveys."""

from pathlib import Path
from typing import Any

from .app import profile_resource

from .place_features import ATTRIBUTION

BUS_REVIEW_URI = "ui://osm-edit/bus-review.html"


@profile_resource(
    BUS_REVIEW_URI,
    name="Interactive bus route review",
    description="Inspect roads, stop platforms and the proposed route relation",
    mime_type="text/html;profile=mcp-app",
)
def bus_review_resource() -> str:
    return Path(__file__).with_name("bus_review.html").read_text(encoding="utf-8")


def snap_review_geojson(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    features = []
    for review in reviews:
        index = review["point_index"]
        point = review["input_point"]
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "feature": "survey_point",
                    "point_index": index,
                    "name": f"Survey point {index}",
                    "marker-color": "#111827",
                },
                "geometry": {
                    "type": "Point",
                    "coordinates": [point["lon"], point["lat"]],
                },
            }
        )
        for candidate in review["candidates"]:
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "feature": "road_candidate",
                        "point_index": index,
                        "way_id": candidate["way_id"],
                        "segment_index": candidate["segment_index"],
                        **(candidate["choice"] or {}),
                        "name": candidate["name"] or f"OSM way {candidate['way_id']}",
                        "selected": candidate["selected"],
                        "distance_m": candidate["distance_m"],
                        "allowed_directions": ", ".join(
                            candidate["allowed_directions"]
                        ),
                        "stroke": "#2563eb" if candidate["selected"] else "#d97706",
                    },
                    "geometry": candidate["segment_geometry"],
                }
            )
    return {
        "type": "FeatureCollection",
        "attribution": ATTRIBUTION,
        "features": features,
    }
